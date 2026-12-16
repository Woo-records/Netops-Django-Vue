from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("system", "0003_user_permission"),
    ]

    operations = [
        # 这个字段现在既记失败原因，也记成功操作摘要（重置密码、解锁、备份等），
        # 叫「错误详情」会误导，改成「操作详情」
        migrations.AlterField(
            model_name="operationlog",
            name="detail",
            field=models.TextField(blank=True, default="", verbose_name="操作详情"),
        ),
    ]
