"""供应商 OU / VPN 组同步：页面「从域控同步」与每周定时任务共用。

原实现每处理一个供应商就全量拉一次安全组（N 个供应商 = N 次 LDAP 查询），
供应商一多要跑好几分钟；这里把 OU 和组各查一次，在内存里匹配。
"""
from django.conf import settings
from django.utils import timezone

from core.ldap_sync import fetch_entries
from plugins.supplier.models import Supplier


def in_supplier_branch(dn, branch=None):
    """只保留配置的供应商分支下的 OU。"""
    supplier_ou = branch or getattr(settings, "AD_SUPPLIER_OU", "") or ""
    return bool(supplier_ou) and supplier_ou.split(",")[0] in dn


def _vpn_groups():
    """一次性拉全部安全组，只留名称含 vpn 的，返回 [(组DN, 组名)]（保持域控返回顺序）。"""
    entries = fetch_entries("(objectClass=group)", attributes=["cn", "distinguishedName"],
                            limit=2000)
    groups = []
    for entry in entries:
        dn = entry.get("distinguishedName") or ""
        name = str(entry.get("cn") or "")
        if dn and "vpn" in name.lower():
            groups.append((dn, name))
    return groups


def find_vpn_group(ou_dn, groups):
    """在指定 OU 下找含 VPN 的组（子 OU 里的也算），返回组 DN。"""
    if not ou_dn:
        return ""
    for dn, _ in groups:
        if dn.endswith(ou_dn):
            return dn
    return ""


def sync_suppliers():
    """同步供应商组织单元 + 各自 VPN 组，返回新增/更新/补组数量。"""
    entries = fetch_entries("(objectClass=organizationalUnit)",
                            attributes=["ou", "distinguishedName"], limit=2000)
    existing = {s.distinguishedName: s for s in Supplier.objects.all()}
    create, update = [], []
    for entry in entries:
        dn = entry.get("distinguishedName") or ""
        if not in_supplier_branch(dn):
            continue
        name = entry.get("ou") or dn.split(",")[0].replace("OU=", "")
        obj = existing.get(dn)
        if obj:
            # 只有名字真的变了才写库，避免每周一次无意义的全表 UPDATE
            if (obj.name or "") != name:
                obj.name = name
                obj.update_datetime = timezone.now()
                update.append(obj)
        else:
            create.append(Supplier(distinguishedName=dn, name=name))

    if create:
        Supplier.objects.bulk_create(create, batch_size=300, ignore_conflicts=True)
    if update:
        Supplier.objects.bulk_update(update, ["name", "update_datetime"], batch_size=300)

    # 回填每个供应商的 VPN 组与组 DN
    groups = _vpn_groups()
    vpn_filled = 0
    for supplier in Supplier.objects.all():
        group_dn = find_vpn_group(supplier.distinguishedName or "", groups)
        if group_dn and group_dn != supplier.vpnGroupDN:
            supplier.vpnGroupDN = group_dn
            supplier.vpnGroup = group_dn.split(",")[0].replace("CN=", "")
            supplier.save(update_fields=["vpnGroup", "vpnGroupDN", "update_datetime"])
            vpn_filled += 1

    return {"created": len(create), "updated": len(update), "vpn_filled": vpn_filled,
            "total": Supplier.objects.count()}
