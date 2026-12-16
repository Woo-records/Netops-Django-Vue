from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("system", "0004_operationlog_detail_label"),
    ]

    operations = [
        migrations.CreateModel(
            name="ModuleVisit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("create_datetime", models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="创建时间")),
                ("update_datetime", models.DateTimeField(auto_now=True, verbose_name="更新时间")),
                ("path", models.CharField(max_length=200, unique=True, verbose_name="模块路径")),
                ("name", models.CharField(max_length=100, verbose_name="模块名称")),
                ("count", models.IntegerField(default=0, verbose_name="访问次数")),
                ("last_visit", models.DateTimeField(blank=True, null=True, verbose_name="最近访问")),
            ],
            options={"db_table": "sys_module_visit", "verbose_name": "模块访问次数",
                     "ordering": ("-count",)},
        ),
    ]
