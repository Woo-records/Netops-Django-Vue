#!/bin/bash
# ============================================================
# 无线设备非法接入检测系统 - Linux部署脚本
# ============================================================
# 用法: bash deploy.sh
# 功能: 创建虚拟环境、安装依赖、生成示例配置、验证运行
# ============================================================

set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$PROJECT_DIR/venv"
PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "============================================================"
echo "  无线设备非法接入检测系统 - 部署脚本"
echo "============================================================"
echo "项目目录: $PROJECT_DIR"
echo "Python:   $PYTHON_BIN"
echo ""

# 1. 检查Python版本
echo "[1/5] 检查Python环境..."
if ! command -v $PYTHON_BIN &> /dev/null; then
    echo "  错误: 未找到 $PYTHON_BIN，请先安装Python 3.8+"
    exit 1
fi
PY_VERSION=$($PYTHON_BIN -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
echo "  Python版本: $PY_VERSION"

# 2. 创建虚拟环境
echo ""
echo "[2/5] 创建虚拟环境..."
if [ -d "$VENV_DIR" ]; then
    echo "  虚拟环境已存在，跳过"
else
    $PYTHON_BIN -m venv "$VENV_DIR"
    echo "  虚拟环境已创建: $VENV_DIR"
fi

# 3. 安装依赖
echo ""
echo "[3/5] 安装Python依赖..."
"$VENV_DIR/bin/pip" install --upgrade pip -q
"$VENV_DIR/bin/pip" install -r "$PROJECT_DIR/requirements.txt" -q
echo "  依赖安装完成"

# 4. 检查配置
echo ""
echo "[4/5] 检查配置文件..."
if [ ! -f "$PROJECT_DIR/config.py" ]; then
    echo "  错误: config.py 不存在"
    exit 1
fi
echo "  配置文件存在，请确认已修改 config.py 中的以下内容:"
echo "    - DB_CONFIG: MySQL连接信息"
echo "    - FEISHU_CONFIG: 飞书表格读取方式(api/csv)"
echo "    - SMTP_CONFIG: 邮件发送配置(可选)"
echo ""

# 5. 测试运行
echo "[5/5] 测试运行(模拟数据模式)..."
cd "$PROJECT_DIR"
"$VENV_DIR/bin/python" main.py --test --no-mail
echo ""
echo "============================================================"
echo "  部署完成!"
echo "============================================================"
echo ""
echo "下一步:"
echo "  1. 修改 config.py 填入真实的MySQL和飞书配置"
echo "  2. 手动运行一次验证: $VENV_DIR/bin/python main.py"
echo "  3. 配置定时任务: bash cron_setup.sh"
echo ""
echo "常用命令:"
echo "  测试模式:    $VENV_DIR/bin/python main.py --test --no-mail"
echo "  正式运行:    $VENV_DIR/bin/python main.py"
echo "  跳过扫描:    $VENV_DIR/bin/python main.py --skip-scan"
echo "  详细日志:    $VENV_DIR/bin/python main.py --verbose"
echo ""
