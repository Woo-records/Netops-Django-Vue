"""插件注册表。

这是相对原项目最大的结构性改动：业务模块不再需要
    - 往 settings.INSTALLED_APPS 里加一行
    - 往 urls.py 里加一段 include
    - 手动去后台建菜单

只需要在 plugins/<key>/api.py 上用 @register 声明一次，
URL、菜单、权限按钮、前端路由全部自动生成。
"""
from dataclasses import dataclass, field
from typing import Callable, Optional

REGISTRY: dict[str, "ResourceMeta"] = {}


@dataclass
class ResourceMeta:
    key: str
    name: str
    viewset: Callable
    model: object
    group: str = "业务管理"
    icon: str = "Grid"
    path: str = ""
    order: int = 100
    # 自动生成的按钮权限：value 前缀 + 标准动作
    actions: list = field(default_factory=lambda: ["add", "edit", "del", "export", "import"])

    @property
    def route_path(self):
        return self.path or f"/plugins/{self.key}"

    @property
    def component(self):
        return "plugins/dynamic.vue"

    def menu_payload(self):
        return {
            "key": self.key,
            "name": self.name,
            "group": self.group,
            "icon": self.icon,
            "path": self.route_path,
            "order": self.order,
            "component": self.component,
        }


def register(key, name, model, group="业务管理", icon="Grid", path=None, order=100,
             actions=None):
    """装饰器：把 ViewSet 注册成一个可由配置驱动的资源。"""

    def wrapper(viewset_cls):
        REGISTRY[key] = ResourceMeta(
            key=key,
            name=name,
            viewset=viewset_cls,
            model=model,
            group=group,
            icon=icon,
            path=path,
            order=order,
            actions=actions or ["add", "edit", "del", "export", "import"],
        )
        viewset_cls.resource_meta = REGISTRY[key]
        return viewset_cls

    return wrapper


def get_meta(key) -> Optional[ResourceMeta]:
    return REGISTRY.get(key)


def grouped_resources():
    """按分组聚合，供菜单初始化使用。"""
    groups: dict[str, list] = {}
    for meta in sorted(REGISTRY.values(), key=lambda m: (m.group, m.order, m.key)):
        groups.setdefault(meta.group, []).append(meta)
    return groups
