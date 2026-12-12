"""读取科研实验、模型与有界探索配置。"""
import json
import os
from model.ModelClient import ModelClient
from dataclasses import dataclass, field


@dataclass
class NovelRestoreConfig:
    repository: str = ""
    run_directory: str = ""
    model_config_path: str = ""
    max_batches: int = 5
    content_repairs: int = 1
    extra_branches: int = 0
    explore_at_entry: bool = False
    writing_request: str = ""
    writing_style: str = ""
    model: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: str) -> "NovelRestoreConfig":
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        base = os.path.dirname(os.path.abspath(path))

        def resolve(p):
            return os.path.normpath(os.path.join(base, p)) if p else ""

        if not isinstance(raw, dict):
            raise ValueError(f"{path}: 需要实验配置对象")
        problems = []
        for key, default, low, high in (("max_batches", 5, 1, 20), ("extra_branches", 0, 0, None),
                                         ("content_repairs", 1, 0, 1)):
            v = raw.get(key, default)
            if type(v) is not int or v < low or (high is not None and v > high):
                problems.append(key)
        for key in ("repository", "run_directory", "model_config_path"):
            if not isinstance(raw.get(key), str) or not raw[key].strip():
                problems.append(key)
        if type(raw.get("explore_at_entry", False)) is not bool:
            problems.append("explore_at_entry")
        if not isinstance(raw.get("writing_request", ""), str):
            problems.append("writing_request")
        if "concurrency" in raw:
            problems.append("concurrency")  # this entry point does not accept this legacy override
        if problems:
            raise ValueError("无效配置 " + "、".join(f"{path}/{key}" for key in problems))
        model_cfg = ModelClient.read_config(resolve(raw["model_config_path"]))
        return cls(
            repository=resolve(raw.get("repository", "")),
            run_directory=resolve(raw.get("run_directory", "")),
            model_config_path=resolve(raw.get("model_config_path", "")),
            max_batches=raw.get("max_batches", 5),
            content_repairs=raw.get("content_repairs", 1),
            extra_branches=raw.get("extra_branches", 0),
            explore_at_entry=raw.get("explore_at_entry", False),
            writing_request=raw.get("writing_request", ""),
            writing_style=raw.get("writing_style", ""),
            model=model_cfg,
        )
