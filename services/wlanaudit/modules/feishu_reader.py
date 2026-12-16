# -*- coding: utf-8 -*-
"""
飞书多维表格读取模块
====================
支持两种模式：
1. api: 通过飞书开放平台API自动读取（需要 App ID/Secret）
2. csv: 从本地CSV读取（用户手动从飞书导出，适合测试或无API凭证时）

两种模式返回相同的数据结构：[{mac, ...其他字段}, ...]
"""

import csv
import logging
import os
import time
from typing import List, Dict, Any

import requests

logger = logging.getLogger(__name__)


class FeishuReader:
    """飞书多维表格授权白名单读取器"""

    def __init__(self, feishu_config: dict):
        self.config = feishu_config
        self.mode = feishu_config.get("mode", "csv")
        self.mac_field = feishu_config.get("mac_field", "mac")

    def fetch_authorized_macs(self) -> List[Dict[str, Any]]:
        """
        读取授权设备列表
        :return: 授权设备字典列表，每个字典至少包含 mac 字段
        """
        if self.mode == "api":
            return self._fetch_via_api()
        elif self.mode == "csv":
            return self._fetch_via_csv()
        else:
            raise ValueError(f"不支持的飞书读取模式: {self.mode}（应为 api 或 csv）")

    # ============== API 模式 ==============
    def _authorized_sources(self) -> List[Dict[str, Any]]:
        """
        授权源列表：优先使用 authorized_tables（多表合并），
        未配置时回退到单表 table_id，保持旧行为。
        每张表可带 require 字段过滤条件（如 可信状态=信任设备）。
        """
        sources = []
        for table in self.config.get("authorized_tables") or []:
            if not isinstance(table, dict):
                continue
            table_id = str(table.get("table_id") or "").strip()
            if not table_id:
                continue
            sources.append({
                "name": str(table.get("name") or table_id),
                "table_id": table_id,
                "mac_field": str(table.get("mac_field") or self.mac_field),
                "require": table.get("require") or {},
            })
        if sources:
            return sources
        table_id = str(self.config.get("table_id") or "").strip()
        if not table_id:
            return []
        return [{"name": table_id, "table_id": table_id,
                 "mac_field": self.mac_field, "require": {}}]

    def _match_require(self, fields: dict, require: dict) -> bool:
        """require 中每个字段的取值都必须在允许列表内，才计入授权"""
        for field_name, allowed in (require or {}).items():
            allowed_values = allowed if isinstance(allowed, (list, tuple)) else [allowed]
            allowed_text = {str(value).strip() for value in allowed_values}
            actual = self._extract_field_value(fields, field_name)
            if actual is None or str(actual).strip() not in allowed_text:
                return False
        return True

    def _fetch_via_api(self) -> List[Dict[str, Any]]:
        """通过飞书开放平台API读取多维表格（支持多张授权表合并）"""
        app_id = self.config.get("app_id", "")
        app_secret = self.config.get("app_secret", "")
        app_token = self.config.get("app_token", "")
        sources = self._authorized_sources()

        if not all([app_id, app_secret, app_token]) or not sources:
            raise ValueError("API模式缺少必要凭证，请补全 app_id/app_secret/app_token/table_id")

        # 1. 获取 tenant_access_token
        token = self._get_tenant_access_token(app_id, app_secret)
        logger.info("获取飞书 tenant_access_token 成功")

        # 2. 逐表分页读取并过滤，按MAC去重合并
        authorized = []
        seen_macs = set()
        for source in sources:
            records = self._list_bitable_records(token, app_token, source["table_id"])
            kept = 0
            for rec in records:
                fields = rec.get("fields", {})
                if not self._match_require(fields, source["require"]):
                    continue
                mac_value = self._extract_field_value(fields, source["mac_field"])
                if not mac_value:
                    continue
                mac_normalized = self._normalize_mac(str(mac_value).strip())
                if not mac_normalized or mac_normalized in seen_macs:
                    continue
                seen_macs.add(mac_normalized)
                item = {"mac": mac_normalized, "source_table": source["name"]}
                # 保留其他字段（如设备名、所属人等）
                for k, v in fields.items():
                    if k != source["mac_field"]:
                        item[k] = self._extract_field_value(fields, k)
                authorized.append(item)
                kept += 1
            logger.info(f"授权表[{source['name']}] 读取 {len(records)} 条，"
                        f"过滤后新增授权 {kept} 条")
        logger.info(f"飞书授权白名单合并完成，共 {len(authorized)} 个唯一MAC")
        return authorized

    def _get_tenant_access_token(self, app_id: str, app_secret: str) -> str:
        url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        payload = {"app_id": app_id, "app_secret": app_secret}
        resp = requests.post(url, json=payload, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"获取飞书token失败: {data}")
        return data["tenant_access_token"]

    def _list_bitable_records(self, token: str, app_token: str, table_id: str) -> list:
        """
        分页读取多维表格记录。
        优先用 GET /records (list 接口，最稳定)，
        失败时回退到 POST /records/search。
        """
        # 方案A: GET /records（list 接口，文档明确，参数走 query string，不需要 body）
        try:
            return self._list_via_get(token, app_token, table_id)
        except Exception as e:
            logger.warning(f"GET /records 失败，尝试回退到 POST /records/search: {e}")
            return self._search_via_post(token, app_token, table_id)

    def _list_via_get(self, token: str, app_token: str, table_id: str) -> list:
        """GET /open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records"""
        url = (f"https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}"
               f"/tables/{table_id}/records")
        headers = {"Authorization": f"Bearer {token}"}
        all_records = []
        page_token = None
        page_no = 0
        while True:
            page_no += 1
            params = {"page_size": 500}
            if page_token:
                params["page_token"] = page_token
            resp = requests.get(url, headers=headers, params=params, timeout=30)
            # 飞书业务错误可能用 HTTP 4xx 返回，但 body 里才有真正的 code/msg
            # 所以先尝试解析 body，提取飞书的具体错误码，而不是抛模糊的 HTTP 错误
            try:
                data = resp.json()
            except Exception:
                logger.error(f"GET /records HTTP {resp.status_code} 且响应非JSON: {resp.text[:500]}")
                resp.raise_for_status()
                raise
            if data.get("code") != 0:
                # 友好错误：飞书 code + msg，方便定位权限/参数问题
                feishu_code = data.get("code")
                feishu_msg = data.get("msg", "")
                logger.error(f"GET /records 飞书业务错误 code={feishu_code}: {feishu_msg}")
                # 权限错误（99991672）给出特别提示
                if feishu_code == 99991672:
                    raise RuntimeError(
                        "飞书应用权限不足：请到飞书开放平台 → 应用 → 权限管理，"
                        "开通 [bitable:app:readonly]（查看、评论和导出多维表格）权限，"
                        "然后【发布应用版本】使其生效，再把应用添加为多维表格的协作者（可阅读权限）。"
                    )
                raise RuntimeError(f"读取多维表格失败: 飞书code={feishu_code} msg={feishu_msg}")
            items = data.get("data", {}).get("items", [])
            all_records.extend(items)
            has_more = data.get("data", {}).get("has_more", False)
            logger.debug(f"GET /records 第{page_no}页: 本页{len(items)}条, 累计{len(all_records)}条, has_more={has_more}")
            if not has_more:
                break
            page_token = data["data"].get("page_token")
            time.sleep(0.3)
        return all_records

    def _search_via_post(self, token: str, app_token: str, table_id: str) -> list:
        """POST /records/search（search 接口，body 必须非空）"""
        url = (f"https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}"
               f"/tables/{table_id}/records/search")
        headers = {"Authorization": f"Bearer {token}",
                   "Content-Type": "application/json; charset=utf-8"}
        all_records = []
        page_token = None
        page_no = 0
        while True:
            page_no += 1
            # search 接口要求 body 非空，必须带 page_size
            body = {"page_size": 500}
            params = {}
            if page_token:
                params["page_token"] = page_token
            resp = requests.post(url, headers=headers, params=params, json=body, timeout=30)
            try:
                data = resp.json()
            except Exception:
                logger.error(f"POST /records/search HTTP {resp.status_code} 且响应非JSON: {resp.text[:500]}")
                resp.raise_for_status()
                raise
            if data.get("code") != 0:
                feishu_code = data.get("code")
                feishu_msg = data.get("msg", "")
                logger.error(f"POST /records/search 飞书业务错误 code={feishu_code}: {feishu_msg}")
                if feishu_code == 99991672:
                    raise RuntimeError(
                        "飞书应用权限不足：请到飞书开放平台 → 应用 → 权限管理，"
                        "开通 [bitable:app:readonly] 权限，发布版本生效，并把应用添加为多维表格协作者。"
                    )
                raise RuntimeError(f"读取多维表格失败: 飞书code={feishu_code} msg={feishu_msg}")
            items = data.get("data", {}).get("items", [])
            all_records.extend(items)
            has_more = data.get("data", {}).get("has_more", False)
            logger.debug(f"POST /records/search 第{page_no}页: 本页{len(items)}条, 累计{len(all_records)}条")
            if not has_more:
                break
            page_token = data["data"].get("page_token")
            time.sleep(0.3)
        return all_records

    @staticmethod
    def _extract_field_value(fields: dict, field_name: str):
        """飞书多维表格字段值可能是 [{text: ...}] 结构，需提取纯文本"""
        val = fields.get(field_name)
        if val is None:
            return None
        if isinstance(val, list):
            texts = []
            for item in val:
                if isinstance(item, dict):
                    texts.append(item.get("text", ""))
                else:
                    texts.append(str(item))
            return "".join(texts).strip()
        if isinstance(val, dict):
            return val.get("text", str(val))
        return str(val).strip()

    # ============== CSV 模式 ==============
    def _fetch_via_csv(self) -> List[Dict[str, Any]]:
        """从本地CSV读取授权设备"""
        csv_path = self.config.get("csv_path", "")
        if not csv_path or not os.path.exists(csv_path):
            logger.warning(f"CSV文件不存在: {csv_path}，将返回空授权列表")
            logger.warning("请从飞书多维表格导出CSV放到该路径，或切换为 api 模式")
            return []

        authorized = []
        with open(csv_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                # 尝试多种可能的MAC字段名
                mac_value = None
                for key in [self.mac_field, "mac", "MAC", "Mac", "MAC地址", "mac地址"]:
                    if key in row and row[key]:
                        mac_value = row[key]
                        break
                if mac_value:
                    mac_normalized = self._normalize_mac(str(mac_value).strip())
                    if mac_normalized:
                        item = dict(row)
                        item["mac"] = mac_normalized
                        authorized.append(item)
        logger.info(f"从CSV读取到 {len(authorized)} 条授权记录: {csv_path}")
        return authorized

    @staticmethod
    def _normalize_mac(mac: str) -> str:
        """MAC地址统一为大写冒号分隔"""
        mac = mac.strip().upper().replace("-", ":").replace(".", "").replace(" ", "")
        if len(mac) == 12 and ":" not in mac:
            mac = ":".join(mac[i:i + 2] for i in range(0, 12, 2))
        return mac


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from config import FEISHU_CONFIG
    logging.basicConfig(level=logging.INFO)
    reader = FeishuReader(FEISHU_CONFIG)
    data = reader.fetch_authorized_macs()
    print(f"授权设备: {len(data)} 台")
    for d in data[:5]:
        print(d)

