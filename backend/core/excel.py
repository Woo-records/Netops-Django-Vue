"""通用 Excel 导入导出。

原项目 17 个模块各写一份 import_data / export_data，平均 40 行，
并且用 pandas 读完再 to_excel 写回临时文件（同一份文件读写两次）——纯属多余。
这里统一为两个函数，表头用模型 verbose_name，导入按表头映射字段。
"""
from io import BytesIO

from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from rest_framework import serializers

from core.exceptions import BizError
from core.formmeta import apply_required, build_form_schema

HEADER_FILL = PatternFill("solid", fgColor="EEF3FA")
REQUIRED_FILL = PatternFill("solid", fgColor="FDECEC")
NOTE_FILL = PatternFill("solid", fgColor="F8FAFC")
REQUIRED_COLOR = "C0392B"


def export_workbook(model, queryset, fields, sheet_title="数据"):
    """fields: 字段名列表；返回 BytesIO。"""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:30]

    meta = {f.name: f for f in model._meta.fields}
    headers = []
    for name in fields:
        field = meta.get(name)
        if field is None:
            continue
        headers.append((name, str(field.verbose_name)))

    for index, (_, label) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=index, value=label)
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center")

    # 有 choices 的字段导出中文名（switch → 交换机）：文件给人看更直观，
    # 而导入侧已支持中文名回流，导出→改→导入 不会因为代码/中文不一致失败
    choice_maps = {name: dict(meta[name].choices) for name, _ in headers
                   if getattr(meta[name], "choices", None)}

    rows = queryset.values_list(*[name for name, _ in headers])
    for row_index, row in enumerate(rows, start=2):
        for col_index, value in enumerate(row, start=1):
            if hasattr(value, "strftime"):
                value = value.strftime("%Y-%m-%d %H:%M:%S")
            name = headers[col_index - 1][0]
            if value is not None and name in choice_maps:
                value = choice_maps[name].get(value, value)
            ws.cell(row=row_index, column=col_index, value=value)

    for index, (_, label) in enumerate(headers, start=1):
        width = max(len(label) * 2 + 4, 12)
        ws.column_dimensions[get_column_letter(index)].width = min(width, 42)
    ws.freeze_panes = "A2"

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def template_workbook(model, fields, serializer_class=None, sheet_title="导入数据", required=()):
    """生成「可直接填、也能直接导回来」的模板。

    第一个 sheet 只放表头（表头文字与导入解析用的 verbose_name 完全一致），
    必填列标红并挂批注；第二个 sheet 是填写说明（必填/类型/可选值/示例）。
    这样既不会因为多一行说明把说明当数据导进去，用户也知道该填什么。
    """
    meta = {f.name: f for f in model._meta.fields}
    schema = build_form_schema(serializer_class, required=required) if serializer_class else {}
    schema = {item["name"]: item for item in schema}

    columns = []
    for name in fields:
        field = meta.get(name)
        if field is None:
            continue
        info = schema.get(name, {})
        options = info.get("options") or []
        columns.append({
            "name": name,
            "label": str(field.verbose_name),
            "required": bool(info.get("required", False)),
            "type": info.get("type", ""),
            "options": [item["label"] for item in options],
            "help": info.get("help_text", "") or (field.help_text or ""),
        })

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:30]

    for index, column in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=index, value=column["label"])
        cell.font = Font(bold=True, color=REQUIRED_COLOR if column["required"] else "1F2937")
        cell.fill = REQUIRED_FILL if column["required"] else HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        note = ["必填" if column["required"] else "选填"]
        if column["options"]:
            note.append("可选值：" + " / ".join(column["options"]))
        if column["help"]:
            note.append(column["help"])
        cell.comment = Comment("\n".join(note), "NetOps")
        ws.column_dimensions[get_column_letter(index)].width = min(
            max(len(column["label"]) * 2 + 4, 14), 40)

    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 26

    # 第二个 sheet：填写说明
    guide = wb.create_sheet("填写说明")
    guide.append(["列名", "是否必填", "类型", "可选值", "填写说明"])
    for cell in guide[1]:
        cell.font = Font(bold=True)
        cell.fill = NOTE_FILL
        cell.alignment = Alignment(horizontal="center")
    for column in columns:
        guide.append([
            column["label"],
            "必填" if column["required"] else "选填",
            column["type"] or "-",
            " / ".join(column["options"]) or "-",
            column["help"] or "-",
        ])
    for index, width in enumerate([22, 10, 12, 40, 48], start=1):
        guide.column_dimensions[get_column_letter(index)].width = width
    guide.freeze_panes = "A2"

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def _normalize_header(name):
    """允许用户在表头后面手写 * 或 （必填），导入时仍然能匹配上。"""
    text = str(name or "").strip().replace(" ", "")
    for suffix in ("（必填）", "(必填)", "*", "＊", "【必填】", "[必填]"):
        text = text.replace(suffix, "")
    return text


def _clean_cell(value):
    """把单元格值规整成可入参的 Python 值。"""
    if hasattr(value, "strftime"):          # 日期单元格 → 字符串
        return value.strftime("%Y-%m-%d %H:%M:%S" if getattr(value, "hour", 0) else "%Y-%m-%d")
    if isinstance(value, float) and value.is_integer():
        return int(value)                   # 100.0 → 100，避免整数字段校验失败
    if isinstance(value, str):
        return value.strip()
    return value


# 导入时的「中文写法/行业叫法」→ 选项代码。
# 模板与下拉里给人看的都是中文 label，但 DRF 的 ChoiceField 只认代码，
# 于是「资产类型=监控摄像头」会被判成"不是合法选项"。
# 这里把 label、代码、常见别名统一映射回代码，让用户照着中文填也能导入。
CHOICE_ALIASES = {
    "asset_type": {
        "监控摄像头": "camera", "摄像头": "camera", "摄像机": "camera", "camera": "camera",
        "ipc": "camera", "nvr": "camera", "视频监控": "camera", "安防摄像头": "camera",
        "安防监控": "camera", "球机": "camera", "枪机": "camera", "半球": "camera",
        "无线ac": "ac", "ac控制器": "ac", "无线控制器": "ac", "ac": "ac", "wlc": "ac",
        "门禁": "door", "安防门禁": "door", "门禁系统": "door", "门禁控制器": "door",
        "门禁主机": "door", "门禁设备": "door", "门禁机": "door", "门禁一体机": "door",
        "道闸": "door", "闸机": "door", "accesscontrol": "door", "door": "door",
        "防火墙": "firewall", "安全设备": "firewall", "防火墙/安全设备": "firewall",
        "fw": "firewall", "ips": "firewall", "waf": "firewall",
        "交换机": "switch", "switch": "switch", "sw": "switch",
        "路由器": "router", "router": "router", "网关": "router", "gw": "router",
        "无线ap": "ap", "ap": "ap", "瘦ap": "ap", "胖ap": "ap", "无线接入点": "ap",
        "物联网设备": "iot", "物联网": "iot", "iot": "iot",
        "服务器": "server", "server": "server",
        "其他": "other", "其它": "other", "other": "other",
    },
    "online": {"在线": "online", "离线": "offline", "未知": "unknown"},
}


def normalize_choice(field, value):
    """把用户填的值对齐到 Django choices 的代码；对不上就原样返回交给校验报错。"""
    choices = [(str(code), str(label)) for code, label in (field.choices or [])]
    if not choices or value is None:
        return value
    text = str(value).strip()
    if not text:
        return value

    key = text.lower().replace(" ", "")
    for code, _label in choices:                       # 1. 已是代码
        if code.lower() == key:
            return code
    for code, label in choices:                        # 2. 与中文名完全一致
        if label.lower().replace(" ", "") == key:
            return code
    alias = CHOICE_ALIASES.get(field.name, {})         # 3. 行业叫法/简称
    if key in alias:
        return alias[key]
    fuzzy = [code for code, label in choices           # 4. 唯一模糊命中（如"核心交换机"）
             if key in label.lower().replace(" ", "")
             or label.lower().replace(" ", "") in key]
    return fuzzy[0] if len(fuzzy) == 1 else value


def _unique_fields(model):
    """模型上带唯一约束的字段（含 unique 与单字段 UniqueConstraint），用于导入去重。"""
    fields = []
    for field in model._meta.concrete_fields:
        if getattr(field, "unique", False) and not getattr(field, "primary_key", False):
            fields.append(field.name)
    for constraint in getattr(model._meta, "constraints", []):
        constraint_type = getattr(constraint, "__class__", None).__name__
        if constraint_type == "UniqueConstraint" and len(constraint.fields) == 1:
            fields.append(constraint.fields[0])
    return list(dict.fromkeys(fields))


def import_rows(model, file, serializer_class, request=None, required=(), dedup_fields=None):
    """按表头关键字匹配字段导入，容错策略：

    1. 表头只要求「关键字匹配」：列顺序可与模板不同，表头可带 * /（必填）后缀；
    2. 逐行独立处理：某一行校验失败或与已有数据重复时跳过并记录行号，不拖垮整批；
    3. 返回 {created, skipped, errors}，重复项单独列出，错误提示到具体行。

    dedup_fields：查重字段组。默认取模型唯一约束字段；子类可显式指定
    （如资产按序列号查重——堆叠设备允许同 IP 多行，序列号才是每台成员的身份）。
    查重只对"该组字段全部非空"的行生效，空值/占位符"-"不参与查重。
    """
    try:
        wb = load_workbook(file, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise BizError(f"文件解析失败：{exc}")

    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise BizError("文件内容为空")

    meta = {str(f.verbose_name): f.name for f in model._meta.fields}
    meta.update({f.name: f.name for f in model._meta.fields})
    fields_meta = {f.name: f for f in model._meta.fields}
    header = [_normalize_header(cell) for cell in rows[0]]
    mapping = {idx: meta[name] for idx, name in enumerate(header) if name in meta}
    if not mapping:
        raise BizError("未识别到可导入的列，请先下载导入模板再填写")

    dedup = list(dedup_fields) if dedup_fields else _unique_fields(model)

    def _key(*values):
        """把一组值规整成查重键：None/空串/"-" 视为未填写（None），其余转字符串。"""
        parts = []
        for value in values:
            if value is None:
                parts.append(None)
            else:
                text = str(value).strip()
                parts.append(text if text and text != "-" else None)
        return tuple(parts)

    # 已有数据的查重键集合，用于内存级去重（也覆盖同文件内多行重复）
    existing = set()
    if dedup:
        for row in model.objects.values_list(*dedup):
            key = _key(*row)
            if all(part is None for part in key):
                continue
            existing.add(key[0] if len(dedup) == 1 else key)

    created, errors = 0, []
    seen_in_file = set()
    # 报错里用中文字段名（"资产名称"），别让用户去猜 name 是第几列
    field_labels = {f.name: str(f.verbose_name) for f in model._meta.fields}

    for line_no, raw in enumerate(rows[1:], start=2):
        if all(cell in (None, "") for cell in raw):
            continue

        payload = {}
        invalid = ""
        for idx, field in mapping.items():
            if idx >= len(raw):
                continue
            value = _clean_cell(raw[idx])
            if value in (None, "", "-"):
                continue    # 空单元格不传，走模型默认值 / 空值
            # 带 choices 的字段：允许直接填中文名（监控摄像头 / 无线AC / 防火墙…），
            # 统一翻译成代码，避免"不是合法选项"把整行拦下来
            field_meta = fields_meta.get(field)
            if field_meta is not None and field_meta.choices:
                value = normalize_choice(field_meta, value)
                codes = {str(code) for code, _ in field_meta.choices}
                if str(value) not in codes:
                    # 不用 DRF 那句生硬的 "不是合法选项"，直接把可选值列出来
                    labels = " / ".join(str(label) for _, label in field_meta.choices)
                    invalid = (f"{field_meta.verbose_name}「{value}」无法识别，"
                               f"可选：{labels}")
                    break
            payload[field] = value
        if invalid:
            errors.append(f"第{line_no}行：{invalid}")
            continue

        # 逐行序列化，错误只影响本行
        serializer = apply_required(
            serializer_class(data=payload, context={"request": request}), required)
        if not serializer.is_valid():
            errors.append(f"第{line_no}行：{_format_errors(serializer.errors, field_labels)}")
            continue

        # 重复检测：查重键命中已有数据或本文件前面的行 → 跳过并提示；
        # 键里有未填写的字段（空/"-"）则不查重，直接放行
        dup_desc = ""
        row_key = None
        if dedup:
            row_key = _key(*[payload.get(field) for field in dedup])
            if all(part is None for part in row_key):
                row_key = None
            if row_key is not None:
                key = row_key[0] if len(dedup) == 1 else row_key
                if key in existing or key in seen_in_file:
                    dup_desc = "，已存在（跳过）"
        if dup_desc:
            errors.append(f"第{line_no}行：{_format_errors(serializer.errors, field_labels)}"
                          if serializer.errors
                          else f"第{line_no}行：重复数据{dup_desc}")
            # 重复行也要登记进 seen_in_file，避免同文件多行重复都提示"已存在"而漏掉
            if row_key is not None:
                seen_in_file.add(row_key[0] if len(dedup) == 1 else row_key)
            continue

        try:
            with transaction.atomic():
                instance = serializer.save()
            created += 1
            if row_key is not None:
                seen_in_file.add(row_key[0] if len(dedup) == 1 else row_key)
                existing.add(row_key[0] if len(dedup) == 1 else row_key)
        except Exception as exc:  # noqa: BLE001
            # 数据库层唯一约束兜底（并发/联合唯一等）
            if _is_duplicate_error(exc):
                errors.append(f"第{line_no}行：重复数据，已跳过")
                continue
            errors.append(f"第{line_no}行：{exc}")
            continue

    # 不再抛异常（异常提示只能带前 8 行，明细会被截断）。
    # 统一返回汇总，视图层据此提示 + 把逐行错误全量写进操作日志。
    return {"created": created, "skipped": len(errors), "errors": errors,
            "all_failed": created == 0 and bool(errors)}


def _format_errors(errors, labels=None):
    """把 serializer.errors 的 dict 拍成 '字段：原因' 的可读文本。

    labels 传入 {字段名: 中文名} 时，报错里显示中文列名（资产名称：该字段是必填项）。
    """
    labels = labels or {}
    parts = []
    for field, msgs in errors.items():
        text = "；".join(str(m) for m in msgs) if isinstance(msgs, (list, tuple)) else str(msgs)
        parts.append(f"{labels.get(field, field)}：{text}")
    return "；".join(parts)


def _is_duplicate_error(exc):
    """判断异常是否为数据库唯一约束冲突（MySQL 1062 / SQLite UNIQUE）。"""
    text = str(exc).lower()
    return "duplicate" in text or "unique" in text or "1062" in text


def excel_response(buffer, filename):
    """把 BytesIO 包装成前端可直接下载的响应。

    DRF 的 Response 会把 bytes 当 JSON 序列化，所以这里必须用 HttpResponse。
    """
    from urllib.parse import quote

    from django.http import HttpResponse

    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
    return response


__all__ = ["export_workbook", "template_workbook", "import_rows", "excel_response", "serializers"]
