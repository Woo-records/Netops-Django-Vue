"""接口冒烟测试。

原项目没有任何测试，改一处配置只能靠手工点页面验证。这里覆盖最关键的链路：
登录 → 拿路由 → 建数据 → 查列表 → 改 → 删，以及权限拦截。
    python manage.py test tests -v 2
"""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from system.models import Dept, Menu, MenuButton, Role

User = get_user_model()


@override_settings(CAPTCHA_ENABLED=False, OPERATION_LOG_ENABLED=False, SINGLE_TOKEN=False)
class ApiSmokeTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dept = Dept.objects.create(name="信息技术部")
        cls.role = Role.objects.create(name="运维", key="ops", data_range=3)
        cls.user = User.objects.create_user(username="tester", password="Test@123456",
                                            name="测试员", dept=cls.dept, is_staff=True)
        cls.user.role.set([cls.role])
        cls.admin = User.objects.create_superuser(username="root", password="<plz-change-me>",
                                                  name="超管", email="admin@example.com")

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def login(self, username="root", password="<plz-change-me>"):
        response = self.client.post("/api/auth/login/",
                                    {"username": username, "password": password}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return response.json()["data"]["access"]

    def auth(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    # ---------------- 认证 ----------------
    def test_health(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.json()["data"]["status"], "up")

    def test_login_success_and_wrong_password(self):
        token = self.login()
        self.assertTrue(token)
        cache.clear()
        response = self.client.post("/api/auth/login/",
                                    {"username": "root", "password": "bad"}, format="json")
        self.assertEqual(response.json()["code"], 4000)

    def test_login_requires_staff(self):
        User.objects.create_user(username="nobody", password="Test@123456", name="无权限")
        response = self.client.post("/api/auth/login/",
                                    {"username": "nobody", "password": "Test@123456"}, format="json")
        self.assertEqual(response.json()["code"], 4000)
        self.assertIn("后台", response.json()["msg"])

    def test_profile(self):
        self.auth(self.login())
        response = self.client.get("/api/auth/profile/")
        self.assertEqual(response.json()["data"]["user"]["username"], "root")

    # ---------------- 权限 ----------------
    def test_unauthenticated_blocked(self):
        response = self.client.get("/api/network_device/")
        self.assertEqual(response.json()["code"], 4001)

    def test_rbac_denies_without_button_permission(self):
        """普通用户没有配置任何接口权限，访问业务接口应被拦截。"""
        self.auth(self.login("tester", "Test@123456"))
        response = self.client.get("/api/network_device/")
        self.assertEqual(response.json()["code"], 4003)

    def test_rbac_allows_with_button_permission(self):
        menu = Menu.objects.create(name="网络设备", path="/plugins/network_device")
        button = MenuButton.objects.create(menu=menu, name="列表", value="network_device:list",
                                           api=r"^/api/network_device/", method=0)
        self.role.menu.set([menu])
        self.role.permission.set([button])
        from core.permissions import bump_permission_version

        bump_permission_version()
        self.auth(self.login("tester", "Test@123456"))
        response = self.client.get("/api/network_device/")
        self.assertEqual(response.json()["code"], 2000, response.json())

    def test_routes_endpoint(self):
        self.auth(self.login())
        response = self.client.get("/api/system/menu/routes/")
        payload = response.json()["data"]
        self.assertIn("menus", payload)
        self.assertIn("perms", payload)

    # ---------------- 业务 CRUD ----------------
    def test_crud_lifecycle(self):
        self.auth(self.login())
        created = self.client.post("/api/network_device/", {
            "device_ip": "192.0.2.1", "device_type": "交换机", "device_vendor": "华为",
            "device_area": "示例区域",
        }, format="json")
        self.assertEqual(created.json()["code"], 2000, created.json())
        pk = created.json()["data"]["id"]

        listed = self.client.get("/api/network_device/", {"page": 1, "limit": 10, "search": "192.0.2"})
        body = listed.json()
        self.assertEqual(body["data"]["total"], 1)
        self.assertEqual(body["data"]["data"][0]["device_ip"], "192.0.2.1")

        updated = self.client.put(f"/api/network_device/{pk}/", {"device_type": "路由器"},
                                  format="json")
        self.assertEqual(updated.json()["data"]["device_type"], "路由器")

        deleted = self.client.delete(f"/api/network_device/{pk}/")
        self.assertEqual(deleted.json()["code"], 2000)
        self.assertEqual(self.client.get("/api/network_device/").json()["data"]["total"], 0)

    def test_batch_delete_and_options(self):
        self.auth(self.login())
        ids = []
        for index in range(3):
            response = self.client.post("/api/wangduan/", {
                "type": 1, "network": f"198.51.100.{index}/24", "name": "办公",
            }, format="json")
            ids.append(response.json()["data"]["id"])

        options = self.client.get("/api/wangduan/options/").json()["data"]
        self.assertEqual(len(options["type"]), 7)

        response = self.client.delete("/api/wangduan/multiple_delete/", {"keys": ids},
                                      format="json")
        self.assertEqual(response.json()["code"], 2000)
        self.assertEqual(self.client.get("/api/wangduan/").json()["data"]["total"], 0)

    def test_excel_export(self):
        self.auth(self.login())
        self.client.post("/api/network_device/", {"device_ip": "192.0.2.99"}, format="json")
        response = self.client.get("/api/network_device/export_excel/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response["Content-Type"])

    def test_validation_error_shape(self):
        """统一响应：字段校验失败也必须是 {code,msg,data}，不能是 DRF 原生结构。"""
        self.auth(self.login())
        response = self.client.post("/api/address_object/", {"ip": "not-an-ip"}, format="json")
        body = response.json()
        self.assertEqual(body["code"], 4000)
        self.assertIn("ip", body["msg"])
