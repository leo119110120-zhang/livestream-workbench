"""飞书线索列的可用类型和最小值提取。禁止根据人员或关联 ID 再查其他资源。"""
from .lead_rules import FOLLOWUPS

HOST = "主播归属"
TYPES = {1:"文本", 2:"数字", 3:"单选", 4:"多选", 5:"日期时间", 7:"复选框", 11:"人员",
         13:"电话", 15:"超链接", 17:"附件", 18:"单向关联", 19:"查找引用", 20:"公式",
         21:"双向关联", 22:"地理位置", 23:"群组", 1001:"创建时间", 1002:"更新时间",
         1003:"创建人", 1004:"修改人", 1005:"自动编号"}
SCALARS = {1,2,3,4,5,7,19,20,1001,1002}
BLOCKED = {"GroupChat","Phone","Email","Attachment","Url","Location","CreatedUser","ModifiedUser"}
LINKABLE = {HOST,"线上账号来源","卡号"}


def type_label(kind):
    return TYPES.get(kind, f"未知类型 {kind}" if type(kind) is int else "未知类型")


def allowed(label, kind, ui, *, confirm_host=False):
    if type(kind) is not int or ui in BLOCKED:
        return False
    if kind == 11 or ui == "User":
        return label == HOST and confirm_host and kind in (11,19,20)
    if label in FOLLOWUPS:
        return kind in (1,19,20)
    return kind in SCALARS or (kind in (18,21) and label in LINKABLE)


def cell(label, value, kind, *, confirm_host=False):
    """只保留本列匹配用的单值。关联只有编号、多人或多条来源时都不猜测。"""
    if not allowed(label,kind,None,confirm_host=confirm_host):
        return None
    if isinstance(value,dict) and "value" in value:
        inner = value.get("type")
        if type(inner) is not int:
            inner = 1 if kind in (19,20) else kind
        if not allowed(label,inner,value.get("ui_type"),confirm_host=confirm_host):
            return None
        return cell(label,value["value"],inner,confirm_host=confirm_host)
    if isinstance(value,list):
        if label in FOLLOWUPS:
            return "".join(str(cell(label,part,kind) or "") for part in value)
        if label == "进电时间" and kind == 1 and value and all(
                isinstance(part,dict) and part.get("type","text") == "text" and
                isinstance(part.get("text"),str) for part in value):
            # 飞书可将同一个文本时间拆成多段富文本。保留原分隔符，不拼接多选项或人员引用。
            return "".join(part["text"] for part in value)
        if len(value)!=1:
            return None
        return cell(label,value[0],kind,confirm_host=confirm_host)
    if kind == 11:
        if label == HOST and confirm_host and isinstance(value,dict) and isinstance(value.get("name"),str):
            return value["name"]
        return None
    if isinstance(value,dict):
        if value.get("type") in ("mention","url","link","email","phone"):
            return None
        if kind in (18,21) or "link_record_ids" in value or "text_arr" in value:
            if label not in LINKABLE:
                return None
            refs = value.get("link_record_ids")
            if refs is not None and (not isinstance(refs,list) or len(refs)!=1):
                return None
            if "text_arr" in value:
                parts = value["text_arr"]
                return parts[0] if isinstance(parts,list) and len(parts)==1 and isinstance(parts[0],str) else None
        return value["text"] if isinstance(value.get("text"),str) else None
    if kind in (18,21):
        return None
    return value if isinstance(value,(str,int,float)) else None


def time_cell_state(fields, name, parsed):
    """只返回状态代号，不输出时间原文。未返回的列不能推断为空白或零点。"""
    if name not in fields:
        return "time_omitted"
    raw = fields[name]
    if raw is None or raw == [] or raw == {} or (isinstance(raw,str) and not raw.strip()):
        return "time_blank"
    if parsed is None:
        return "time_unsupported"
    return None
