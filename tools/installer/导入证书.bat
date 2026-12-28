@echo off
chcp 65001 >nul
setlocal
set "CER=%~dp0ZYERP-CodeSign.cer"
if not exist "%CER%" (
  echo [错误] 未找到同目录下的 ZYERP-CodeSign.cer
  pause
  exit /b 1
)
echo 即将把 ZYERP 自签名证书导入当前用户。
echo 如果弹出“安全警告”窗口，请点击“是”继续。
echo.
certutil -user -addstore Root "%CER%"
if errorlevel 1 (
  echo.
  echo [失败] 导入受信任根证书失败。请右键本脚本，选择“以管理员身份运行”后重试。
  pause
  exit /b 1
)
certutil -user -addstore TrustedPublisher "%CER%" >nul 2>nul
echo.
echo [完成] 证书已导入当前用户。
echo 以后在本机安装或升级 ZYERP 安装包即可显示发布者“五常市志盈米业有限公司”。
echo 注意：SmartScreen 首次仍可能提示，点击“更多信息”再点“仍要运行”。
echo.
pause
exit /b 0