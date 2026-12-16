# -*- coding: utf-8 -*-
"""超级管理员角色 × 后台登录权限 的回归测试。

背景：后台「用户管理」新建账号时只能勾角色，勾了「超级管理员」角色后
sys_user.is_staff / is_superuser 仍是 0，登录接口按「无后台登录权限」拒绝。
修复后：super 角色既是 RBAC 全权限，也等价于后台登录资格。
"""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from system.models import Menu, Role

User = get_user_model()

PWD = "Test@123456"


@override_settings(CAPTCHA_ENABLED=False, OPERATION_LOG_ENABLED=False, SINGLE_TOKEN=False)
class SuperRoleLoginTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.super_role = Role.objects.create(name="超级管理员", key="super", data_range=3)
        cls.ops_role = Role.objects.create(name="运维", key="ops", data_range=3)
        cls.root = User.objects.create_superuser(
            username="root", password=PWD, name="超管", email="admin@example.com")
        cls.menu = Menu.objects.create(name="用户管理", path="/system/user", status="1")

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    # ---------------- helpers ----------------
    def login(self, username, password=PWD):
        return self.client.post("/api/auth/login/",
                                {"username": username, "password": password},
                                format="json").json()

    def auth(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def make_user(self, username, roles):
        user = User.objects.create_user(username=username, password=PWD, name="测试",
                                        is_staff=False)
        user.role.set(roles)
        return user

    # ---------------- 登录闸门 ----------------
    def test_super_role_can_login_and_gets_wildcard_perms(self):
        """只有 super 角色、is_staff=0 的账号也能登录，且权限是 *:*:*。"""
        self.make_user("su1", [self.super_role])
        body = self.login("su1")
        self.assertEqual(body["code"], 2000, body)
        self.assertEqual(body["data"]["perms"], ["*:*:*"])

        self.auth(body["data"]["access"])
        profile = self.client.get("/api/auth/profile/").json()
        self.assertEqual(profile["data"]["perms"], ["*:*:*"])
        routes = self.client.get("/api/system/menu/routes/").json()
        self.assertEqual(routes["code"], 2000, routes)
        # 超管角色看到全部菜单（与 root 一致），而不是只看到角色关联的菜单
        self.assertEqual([m["path"] for m in routes["data"]["menus"]],
                         ["/system/user"])

    def test_plain_role_still_rejected(self):
        """普通角色（非 super）不因修复被放行——仍然没有后台登录权限。"""
        self.make_user("ops1", [self.ops_role])
        body = self.login("ops1")
        self.assertEqual(body["code"], 4000, body)
        self.assertIn("后台", body["msg"])

    def test_staff_without_role_still_can_login(self):
        """历史账号（手工置 is_staff=True）不受影响。"""
        user = User.objects.create_user(username="staff1", password=PWD, name="员工",
                                        is_staff=True)
        user.role.set([self.ops_role])
        self.assertEqual(self.login("staff1")["code"], 2000)

    # ---------------- 新建账号链路 ----------------
    def test_create_user_api_with_super_role_syncs_staff(self):
        """后台新建账号勾 super 角色后，is_staff 自动同步，立刻能登录。"""
        token = self.login("root")["data"]["access"]
        self.auth(token)
        created = self.client.post("/api/system/user/", {
            "username": "ludong.hu", "name": "董明浩", "password": PWD,
            "is_active": True, "role": [self.super_role.pk],
        }, format="json").json()
        self.assertEqual(created["code"], 2000, created)

        user = User.objects.get(username="ludong.hu")
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)

        self.client.credentials()
        body = self.login("ludong.hu")
        self.assertEqual(body["code"], 2000, body)
        self.assertEqual(body["data"]["perms"], ["*:*:*"])

    def test_set_permissions_with_super_role_syncs_staff(self):
        """对已有账号「授权」为 super 角色，同样回写 is_staff。"""
        user = self.make_user("grant1", [self.ops_role])
        token = self.login("root")["data"]["access"]
        self.auth(token)
        resp = self.client.put(f"/api/system/user/{user.pk}/set_permissions/",
                               {"role": [self.super_role.pk]}, format="json").json()
        self.assertEqual(resp["code"], 2000, resp)
        user.refresh_from_db()
        self.assertTrue(user.is_staff)
        self.client.credentials()
        self.assertEqual(self.login("grant1")["code"], 2000)

    def test_removing_super_role_revokes_staff(self):
        """撤掉 super 角色后 is_staff 收回，避免权限只增不减。"""
        user = self.make_user("su2", [self.super_role])
        token = self.login("root")["data"]["access"]
        self.auth(token)
        self.client.put(f"/api/system/user/{user.pk}/set_permissions/",
                        {"role": [self.ops_role.pk]}, format="json")
        user.refresh_from_db()
        self.assertFalse(user.is_staff)
        self.client.credentials()
        self.assertEqual(self.login("su2")["code"], 4000)

    # ---------------- 越权判定一致 ----------------
    def test_super_role_bypasses_rbac_but_respects_other_super_admin(self):
        """super 角色用户不该被当成「可编辑超管账号」的例外，也不能改 root。"""
        self.make_user("su3", [self.super_role])
        token = self.login("su3")["data"]["access"]
        self.auth(token)
        resp = self.client.put(f"/api/system/user/{self.root.pk}/reset_password/",
                               {"password": PWD}, format="json").json()
        self.assertEqual(resp["code"], 4000, resp)
        self.assertIn("超级管理员", resp["msg"])

