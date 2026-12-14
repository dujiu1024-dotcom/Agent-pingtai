#!/bin/bash
cd "$(dirname "$0")"

echo "=========================================="
echo "  FDE 平台服务"
echo "  地址: https://127.0.0.1:8000/"
echo "=========================================="
echo ""

if ! bash deploy/service/fde-service.sh status | grep -q "Platform /health/live.*OK"; then
    bash deploy/service/fde-service.sh start
    echo ""
    echo "等待服务就绪..."
    for _ in $(seq 1 20); do
        code=$(curl -sk -o /dev/null -w "%{http_code}" --max-time 3 https://127.0.0.1:8000/health/live 2>/dev/null)
        [ "$code" = "200" ] && break
        sleep 2
    done
fi

bash deploy/service/fde-service.sh status
open "https://127.0.0.1:8000/"
echo ""
read -p "按回车关闭此窗口（服务继续在后台运行）..."
