#!/bin/bash
# ============================================================
# 无线设备非法接入检测系统 - cron定时任务配置
# ============================================================
# 功能: 配置每日定时执行审计
# 默认: 每天 09:00 执行一次
# ============================================================

set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_PYTHON="$PROJECT_DIR/venv/bin/python"
CRON_SCHEDULE="${1:-0 9 * * *}"  # 默认每天9点，可传入自定义cron表达式
LOG_FILE="$PROJECT_DIR/output/logs/cron.log"

echo "============================================================"
echo "  配置cron定时任务"
echo "============================================================"
echo "项目目录:    $PROJECT_DIR"
echo "定时表达式:  $CRON_SCHEDULE  (分 时 日 月 周)"
echo "日志文件:    $LOG_FILE"
echo ""

# 检查虚拟环境
if [ ! -f "$VENV_PYTHON" ]; then
    echo "错误: 虚拟环境不存在，请先运行 bash deploy.sh"
    exit 1
fi

# 确保日志目录存在
mkdir -p "$PROJECT_DIR/output/logs"

# 构建cron任务行
CRON_CMD="cd $PROJECT_DIR && $VENV_PYTHON main.py >> $LOG_FILE 2>&1"
CRON_LINE="$CRON_SCHEDULE $CRON_CMD"

echo "将添加以下cron任务:"
echo "  $CRON_LINE"
echo ""

# 检查是否已存在
if crontab -l 2>/dev/null | grep -qF "$PROJECT_DIR/main.py"; then
    echo "检测到已存在相同项目的cron任务，将更新..."
    # 删除旧任务
    crontab -l 2>/dev/null | grep -vF "$PROJECT_DIR/main.py" | crontab -
    echo "  旧任务已移除"
fi

# 添加新任务
(crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
echo "  新任务已添加"

echo ""
echo "============================================================"
echo "  cron配置完成!"
echo "============================================================"
echo ""
echo "当前所有cron任务:"
crontab -l 2>/dev/null | grep -v "^#"
echo ""
echo "常用cron表达式参考:"
echo "  每天9点:     0 9 * * *"
echo "  每天8点和18点: 0 8,18 * * *"
echo "  每2小时:     0 */2 * * *"
echo "  工作日9点:   0 9 * * 1-5"
echo ""
echo "管理命令:"
echo "  查看任务:  crontab -l"
echo "  编辑任务:  crontab -e"
echo "  删除任务:  crontab -l | grep -v 'main.py' | crontab -"
echo "  查看日志:  tail -f $LOG_FILE"
echo ""
