"""登记表专用的本机维护命令。默认只预览，不暴露网页写接口，不使用个人飞书授权。"""
import argparse
import json
import uuid

from .columns import Column, Plan, digest, title
from .feishu import PermissionDenied, identifier
from .fields import Stop, clean_text
from .lead_access import target
from .lead_sync import ReviewLeads
from .local import Store, atomic_write, home_dir, windows_protect
from .register import Register


KINDS = {"text": 1, "number": 2, "select": 3}


def _name(value):
    name = clean_text("account",value)
    if not name or not name.isprintable():
        raise Stop("请提供单行名称。")
    return name


def _account_options(field, add, rename):
    if (field["type"] != 3 or field.get("is_synced") or field.get("is_extend")
            or field.get("ui_type","SingleSelect") != "SingleSelect" or field.get("description")
            or set(field.get("property") or {}) != {"options"}):
        raise Stop("此字段不是可安全维护的普通单选列，已停止。")
    before = field["property"]["options"]
    if (not isinstance(before,list) or not all(set(o) == {"name","id","color"} and o["id"] for o in before)
            or len({o["id"] for o in before}) != len(before)):
        raise Stop("原选项编号或颜色无法完整保留，未改动。")
    if any(o["name"] == add for o in before):
        if rename:
            raise Stop("新名称已被使用，不能合并已有选项。")
        return None
    options = [o.copy() for o in before]
    if rename:
        matches = [o for o in options if o["name"] == rename]
        if len(matches) != 1:
            raise Stop("无法唯一确定要修改的原选项。")
        matches[0]["name"] = add
    else:
        options.append({"name":add})
    return options


def maintain(reg, name, *, kind=None, option=None, rename=None, apply=False):
    """新增普通字段，或在单选列补选项、按原编号改名。不接受任意链接、资源编号或请求体。"""
    name = _name(name)
    option = _name(option) if option is not None else None
    rename = _name(rename) if rename is not None else None
    if kind is not None and (kind not in KINDS or bool(option) != (kind == "select") or rename):
        raise Stop("仅可新增文本、数字或带初始选项的单选列。")
    if not kind and not option:
        raise Stop("请指定字段类型，或提供要设置的单选项。")
    cfg = reg.store.bound()
    if not cfg or cfg.get("name") != "直播数据登记" or cfg.get("kind") != "bitable":
        raise Stop("只允许维护已绑定的《直播数据登记》。")
    plan, mode = reg._live()
    table = plan.target
    if table.name != "直播数据登记" or table.kind != "bitable" or table.key != cfg["key"]:
        raise Stop("绑定与实际登记表不符。")
    api = reg.api
    source = ReviewLeads(reg.store, None).source()
    if source:
        wiki, lead_table, _, _ = target(source)
        if api.wiki == wiki or table.table == lead_table:
            raise Stop("公司线索表只读，不允许执行登记表维护。")
    path = api._base(table)+"/fields"

    def snapshot():
        data = list(api._pages(path))
        return {identifier(f["field_id"]):f for f in data}

    before = snapshot()
    if (len(before) != len(plan.columns) or any(before.get(c.field_id,{}).get("field_name") != c.name
                                               for c in plan.columns)):
        raise Stop("读取期间表头变化，请重新预览。")
    hits = [f for f in before.values() if title(f["field_name"]) == title(name)]
    if kind:
        if hits:
            raise Stop("原表已有同名字段，不重复新建。")
        # 新字段不应造成同一指标出现多个候选列。
        if any("多个候选" in e or "重名" in e for e in
               Plan(table, [*plan.columns,Column(name,kind,"new")]).problems):
            raise Stop("新字段会与现有列重复，请核对名称。")
        body = {"field_name": name, "type": KINDS[kind]}
        options = [{"name":option}] if option else None
        description = f"新增字段「{name}」"
    else:
        if len(hits) != 1 or hits[0]["field_name"] != name:
            raise Stop("未找到唯一的原字段。")
        field = hits[0]
        field_id = identifier(field["field_id"])
        options = _account_options(field,option,rename)
        if options is None:
            return "选项已存在，无需新增。"
        body = {"field_name": name, "type": 3}
        description = (f"将「{name}」的「{rename}」改名为「{option}」，已有行也会显示新名称" if rename
                       else f"在「{name}」新增「{option}」")
    if options:
        body["property"] = {"options":options}
    if apply is not True:
        return "只读预览 · 直播数据登记 · "+description

    backup = reg.store.root/"config"/"schema-snapshots"/(digest([table.key,before])+".dpapi")
    if not backup.is_file():
        atomic_write(backup,windows_protect(json.dumps(before,ensure_ascii=False).encode()))
    if (json.loads(windows_protect(backup.read_bytes(),decrypt=True)) != before or snapshot() != before
            or reg.store.bound()["key"] != table.key):
        raise Stop("原表或绑定有变化，未写入。")
    try:
        if kind:
            api._request("POST",path,params={"client_token":str(uuid.uuid4())},data=body)
        else:
            api._request("PUT",path+"/"+field_id,data=body)
    except PermissionDenied as exc:
        scope = "base:field:create" if kind else "base:field:update"
        raise Stop(f"{exc} 请核对已发布版本中的应用身份权限 {scope}。") from None
    except Stop as exc:
        raise Stop(f"{exc} 操作结果待核实，先只读检查原表，不自动重发。") from None

    after = snapshot()
    if kind:
        added = set(after)-set(before)
        field_id = next(iter(added)) if len(added) == 1 else None
    changed = after.get(field_id, {})
    ok = (len(after) == len(before)+int(bool(kind)) and changed.get("field_name") == name
          and changed.get("type") == body["type"]
          and all(after.get(k) == f for k,f in before.items() if k != field_id))
    if options:
        actual = (changed.get("property") or {}).get("options",[])
        ok = (ok and len(actual) == len(options)
              and all(a.get("id") and all(a.get(k)==v for k,v in o.items()) for a,o in zip(actual,options)))
    if not ok:
        raise Stop("写入后表头或选项与预期不一致，已保留加密快照，请核实原表。")
    fresh = api.plan(table.key)
    fresh.require_ready()
    fresh.choose_platform_mode(plan.platform_mode)
    fresh.require_mode(mode)
    if reg.store.bound()["key"] != table.key or snapshot() != after:
        raise Stop("回读期间表头或绑定再次变化，请重新核对。")
    # 已核实的维护操作（包括账号改名）也需更新本机单选项基准。
    reg.store.bind(fresh,mode)
    return "已回读核实 · 直播数据登记 · "+description


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("field")
    parser.add_argument("--kind",choices=KINDS)
    parser.add_argument("--option")
    parser.add_argument("--rename-from")
    parser.add_argument("--apply",action="store_true")
    args = parser.parse_args()
    try:
        print(maintain(Register(Store(home_dir())),args.field,kind=args.kind,option=args.option,
                       rename=args.rename_from,apply=args.apply))
    except Stop as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
