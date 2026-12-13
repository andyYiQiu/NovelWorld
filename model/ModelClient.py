"""极简模型客户端：有限请求重试，无跨进程恢复。"""
import json
import os
import re
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError


class ModelResponseError(Exception):
    """接口未交付可用响应。"""


def _inline_refs(schema):
    """把 $defs/$ref 平铺成内联结构；避免模型把 schema 结构当成要回显的数据。"""
    defs = schema.get("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].rsplit("/", 1)[-1]])
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node
    return resolve(schema)


class ModelClient:
    @staticmethod
    def read_config(path):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError(f"{path}: 需要模型配置对象")
        url = data.get("api_url", "")
        try:
            address = urlsplit(url)
            if (not isinstance(url, str) or address.scheme not in ("http", "https")
                    or address.port == 0 or not address.hostname or any(c.isspace() for c in url)):
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ValueError(f"{path}/api_url: 无效的模型地址") from None
        if not isinstance(data.get("model"), str) or not data["model"].strip():
            raise ValueError(f"{path}/model: 缺少模型名称")
        options = data.get("request_options", {})
        if not isinstance(options, dict):
            raise ValueError(f"{path}/request_options: 需要对象")
        for name, value in (("timeout_seconds", data.get("timeout_seconds",600)),
                            ("request_options.max_tokens", options.get("max_tokens")),
                            ("request_options.seed", options.get("seed"))):
            if value is None and name.startswith("request_options"):
                continue
            allowed = (float, int) if name == "timeout_seconds" else (int,)
            minimum = -(2**63) if name.endswith("seed") else 0
            if type(value) not in allowed or not minimum < value < 2**63:
                raise ValueError(f"{path}/{name}: 数值无效")
        for name in ("max_calls", "max_total_tokens", "max_retries"):
            if name in data and (type(data[name]) is not int or data[name] < (0 if name == "max_retries" else 1)):
                raise ValueError(f"{path}/{name}: 数值无效")
        return data

    def __init__(self, config):
        from threading import Lock
        self.lock = Lock()
        self.calls = self.charged = 0
        self.max_calls = config.get("max_calls")
        self.max_total_tokens = config.get("max_total_tokens")
        self.api_url = config["api_url"]
        self.model = config["model"]
        key_env = config.get("api_key_env")
        self.api_key = os.environ.get(key_env or "DEEPSEEK_API_KEY", "").strip()
        if key_env and not self.api_key:
            raise ValueError(f"未设置模型配置指定的环境变量 {key_env}，未发送请求")
        self.timeout = config.get("timeout_seconds", 600)
        self.max_attempts = min(config.get("max_retries", 2), 4) + 1
        self.options = config.get("request_options", {})
        self.max_tokens = self.options.get("max_tokens")
        self.temperature = self.options.get("temperature", config.get("temperature", 0))
        self.effort = config.get("inference_profiles", {}).get("default", {}).get("reasoning_effort")

    @staticmethod
    def completed_text(text, finish_reason):
        if finish_reason not in (None, "stop"):
            raise ValueError(f"未完整交付：{finish_reason}")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("模型未交付文本")
        return text

    def chat(self, messages, max_tokens=None, reasoning_effort=None):
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            **{k: self.options[k] for k in ("seed", "top_p") if k in self.options},
        }
        limit = max_tokens if max_tokens is not None else self.max_tokens
        if limit is not None:
            body["max_tokens"] = limit
        effort = reasoning_effort or self.effort
        if effort is not None:
            body["reasoning_effort"] = effort
        last = None
        for _ in range(self.max_attempts):
            with self.lock:
                if self.max_calls is not None and self.calls >= self.max_calls:
                    raise ModelResponseError("达到请求次数上限")
                if self.max_total_tokens is not None and self.charged >= self.max_total_tokens:
                    raise ModelResponseError("已报告用量达到停止阈值")
                self.calls += 1
            try:
                resp = httpx.post(self.api_url, json=body,
                                  headers={"Authorization": f"Bearer {self.api_key}"}, timeout=self.timeout)
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, dict):
                    raise ValueError("模型响应不是对象")
                usage = data.get("usage")
                tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
                if type(tokens) is int and tokens >= 0:
                    with self.lock:
                        self.charged += tokens
                choice = data["choices"][0]
                text = choice["message"]["content"]
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500 and exc.response.status_code not in (408, 429):
                    raise ModelResponseError(f"模型接口拒绝请求，HTTP {exc.response.status_code}") from exc
                last = exc
                continue
            except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
                last = exc
                continue
            return self.completed_text(text, choice.get("finish_reason"))
        raise ModelResponseError(f"请求 {self.max_attempts} 次均失败：{last}")


def ask(client, instruction, context, contract, reasoning_effort=None, label=None, *, retry_format=True):
    label = label or contract.__name__
    prompt = (instruction + "\n材料：" + json.dumps(context, ensure_ascii=False, sort_keys=True)
              + "\n按以下结构只返回 JSON 数据本身（可能是对象或数组，取决于 type；不要返回 schema、$defs、$ref，也不要输出任何解释文字）："
              + json.dumps(_inline_refs(contract.model_json_schema()), ensure_ascii=False))

    def parse(raw):
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw.strip(), re.S)
        return contract.model_validate_json(fenced.group(1) if fenced else raw, strict=True)

    t0 = perf_counter()
    print(f"▶ {label}", flush=True)
    raw = client.chat([{"role": "user", "content": prompt}], reasoning_effort=reasoning_effort)
    try:
        result = parse(raw)
    except ValidationError as error:
        problems = [{"field": item["loc"], "error": item["msg"]}
                    for item in error.errors(include_input=False, include_url=False)[:6]]
        feedback = json.dumps(problems, ensure_ascii=False)
        if not retry_format:
            raise ValueError(f"{label}回执无效：{feedback}") from error
        print(f"  {label} 结构修正一次｜{feedback}", flush=True)
        raw = client.chat([{"role": "user", "content": prompt + "\n上次交付的结构错误：" + feedback + "\n按原结构重新交付完整 JSON。"}],
                          reasoning_effort=reasoning_effort)
        result = parse(raw)
    print(f"✓ {label}（{perf_counter() - t0:.0f} 秒）", flush=True)
    return result
