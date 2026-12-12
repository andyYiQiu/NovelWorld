"""极简模型客户端：一次发送、一次返回；无账本、无预算、无恢复。"""
import json
import os
import re
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit

import httpx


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
                    or not address.hostname or any(c.isspace() for c in url)):
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ValueError(f"{path}/api_url: 无效的模型地址") from None
        if not isinstance(data.get("model"), str) or not data["model"].strip():
            raise ValueError(f"{path}/model: 缺少模型名称")
        return data

    def __init__(self, config):
        self.api_url = config["api_url"]
        self.model = config["model"]
        self.api_key = os.environ.get(config.get("api_key_env", "DEEPSEEK_API_KEY"), "")
        self.timeout = config.get("timeout_seconds", 600)
        self.max_retries = min(config.get("max_retries", 3), 5)
        self.options = config.get("request_options", {})
        self.max_tokens = self.options.get("max_tokens", 4096)  # null=不限，缺省=4096
        self.temperature = self.options.get("temperature", config.get("temperature", 0))
        self.effort = config.get("inference_profiles", {}).get("default", {}).get("reasoning_effort")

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
        for attempt in range(self.max_retries):
            try:
                resp = httpx.post(self.api_url, json=body,
                                  headers={"Authorization": f"Bearer {self.api_key}"}, timeout=self.timeout)
                resp.raise_for_status()
                data = resp.json()
                text = data["choices"][0]["message"]["content"]
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("模型未交付文本")
                return text
            except Exception as exc:
                last = exc
        raise ModelResponseError(f"请求 {self.max_retries} 次均失败：{last}")


def ask(client, instruction, context, contract, reasoning_effort=None, label=None):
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
    except Exception:
        # 只重试 JSON 格式一次，不重试语义
        raw = client.chat([{"role": "user", "content": prompt + "\n\n你上一条回复不是合法 JSON，请只返回一个 JSON 对象（不要 markdown、不要任何解释）。"}],
                          reasoning_effort=reasoning_effort)
        result = parse(raw)
    print(f"✓ {label}（{perf_counter() - t0:.0f} 秒）", flush=True)
    return result
