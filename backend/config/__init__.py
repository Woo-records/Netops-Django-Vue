from .celery import app as celery_app

__all__ = ("celery_app",)

# 生产环境用纯 Python 的 PyMySQL 替代需要编译的 mysqlclient，
# 免去在精简镜像里装 gcc / mysql-devel。
try:
    import pymysql

    pymysql.install_as_MySQLdb()
except ImportError:  # 使用 SQLite 时不需要
    pass
