from __future__ import annotations

import copy
import hashlib
import os
import uuid
from pathlib import Path
from typing import Any
import yaml


def _revision(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


class AccountPlanService:
    """Small snapshot store; plans are metadata around existing automation profiles."""
    def __init__(self, path: Path): self.path = Path(path).with_name("account-plans.yaml")

    def load(self) -> dict[str, Any]:
        text = self.path.read_text(encoding="utf-8") if self.path.exists() else ""
        raw = yaml.safe_load(text) or {"schema_version": 1, "plans": []}
        if raw.get("schema_version") != 1 or not isinstance(raw.get("plans"), list): raise ValueError("账号方案文档无效")
        return {"revision": _revision(text), "raw": raw, "yaml_text": text}

    def _save(self, raw: dict[str, Any]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name("." + self.path.name + ".tmp")
        temp.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
        os.replace(temp, self.path)
        return self.load()

    def list(self, account_id: str | None = None):
        plans = self.load()["raw"]["plans"]
        return [copy.deepcopy(x) for x in plans if account_id is None or x.get("account_id") == account_id or x.get("scope") == "global"]

    def get(self, account_id: str, plan_id: str) -> dict[str, Any]:
        plan = next((item for item in self.load()["raw"]["plans"]
                     if item.get("id") == plan_id and item.get("account_id") == account_id and item.get("scope") == "account"), None)
        if plan is None:
            raise FileNotFoundError("账号方案不存在")
        return copy.deepcopy(plan)

    @staticmethod
    def _copy_into(raw: dict[str, Any], account_id: str, source: dict[str, Any], name: str, fixed_rounds: int):
        source_id = source.get("source_id") or source.get("id")
        existing = [item for item in raw["plans"] if item.get("account_id") == account_id and item.get("source_id") == source_id]
        plan = copy.deepcopy(source)
        plan.update({"id": existing[-1]["id"] if existing else "account-" + uuid.uuid4().hex[:12],
                     "name": name.strip() or source.get("name", "账号方案"), "scope": "account", "account_id": account_id,
                     "source_id": source_id, "fixed_rounds": fixed_rounds, "enabled": any(item.get("enabled") for item in existing)})
        raw["plans"] = [item for item in raw["plans"] if not (item.get("account_id") == account_id and item.get("source_id") == source_id)]
        raw["plans"].append(plan)

    def copy_global(self, account_id: str, source: dict[str, Any], name: str, fixed_rounds: int = 1):
        if not isinstance(fixed_rounds, int) or isinstance(fixed_rounds, bool) or not 1 <= fixed_rounds <= 100:
            raise ValueError("fixed_rounds 必须是 1 到 100 的整数")
        raw = self.load()["raw"]
        self._copy_into(raw,account_id,source,name,fixed_rounds)
        return self._save(raw)

    def bulk_copy_global(self, account_ids: list[str], source: dict[str, Any], name: str, fixed_rounds: int = 1):
        if not isinstance(fixed_rounds, int) or isinstance(fixed_rounds, bool) or not 1 <= fixed_rounds <= 100:
            raise ValueError("fixed_rounds 必须是 1 到 100 的整数")
        raw = self.load()["raw"]
        for account_id in account_ids:
            self._copy_into(raw,account_id,source,name,fixed_rounds)
        return self._save(raw)

    def bulk_sync(self, account_ids: list[str], source: dict[str, Any], fixed_rounds: int = 1):
        if not account_ids: raise ValueError("至少选择一个目标账号")
        raw = self.load()["raw"]
        for account_id in account_ids:
            self._copy_into(raw,account_id,source,str(source.get("name","")),fixed_rounds)
        return self._save(raw)

    def common_source_ids(self, account_ids: list[str]):
        plans = self.load()["raw"]["plans"]
        sets = [{str(p.get("source_id")) for p in plans if p.get("account_id") == account_id and p.get("source_id")} for account_id in account_ids]
        return sorted(set.intersection(*sets)) if sets else []

    def bulk_enable(self, account_ids: list[str], source_id: str):
        if not account_ids: raise ValueError("至少选择一个账号")
        raw = self.load()["raw"]; selected = []
        for account_id in account_ids:
            matches = [p for p in raw["plans"] if p.get("account_id") == account_id and str(p.get("source_id")) == source_id]
            if not matches: raise ValueError(f"账号 {account_id} 不存在来源为 {source_id} 的方案")
            selected.append(matches[-1])
        for account_id, target in zip(account_ids, selected):
            for plan in raw["plans"]:
                if plan.get("account_id") == account_id: plan["enabled"] = plan is target
        return self._save(raw)

    def save(self, plan: dict[str, Any]):
        if not plan.get("id") or not plan.get("name"): raise ValueError("方案 ID 和名称不能为空")
        if plan.get("scope") not in {"global", "account"}: raise ValueError("方案 scope 无效")
        if plan.get("scope") == "account" and not plan.get("account_id"): raise ValueError("账号方案必须归属账号")
        fixed_rounds = plan.get("fixed_rounds", 1)
        if not isinstance(fixed_rounds, int) or isinstance(fixed_rounds, bool) or not 1 <= fixed_rounds <= 100:
            raise ValueError("fixed_rounds 必须是 1 到 100 的整数")
        raw = self.load()["raw"]; plans = raw["plans"]; replaced = False
        for index, item in enumerate(plans):
            if item.get("id") == plan["id"]: plans[index] = copy.deepcopy(plan); replaced = True; break
        if not replaced: plans.append(copy.deepcopy(plan))
        if plan.get("scope") == "account" and plan.get("enabled"):
            for item in plans:
                if item.get("account_id") == plan.get("account_id") and item.get("id") != plan.get("id"): item["enabled"] = False
        return self._save(raw)

    def delete(self, account_id: str, plan_id: str):
        raw = self.load()["raw"]
        plans = raw["plans"]
        if not any(item.get("id") == plan_id and item.get("account_id") == account_id and item.get("scope") == "account" for item in plans):
            raise FileNotFoundError("账号方案不存在")
        raw["plans"] = [item for item in plans if item.get("id") != plan_id]
        return self._save(raw)
