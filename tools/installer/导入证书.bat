@echo off
chcp 65001 >nul
setlocal
set "CER=%~dp0ZYERP-CodeSign.cer"
set "THUMB=4FC36E9A04BD33202B0F6757FF4B7D8C310251B7"
if not exist "%CER%" (
  echo [错误] 未找到同目录下的 ZYERP-CodeSign.cer
  pause
  exit /b 1
)
reg query "HKCU\Software\Microsoft\SystemCertificates\Root\Certificates\%THUMB%" >nul 2>nul
if not errorlevel 1 (
  echo [完成] 当前用户已经导入 ZYERP 证书。
  pause
  exit /b 0
)
echo 即将把 ZYERP 自签名证书导入当前用户。
echo 如果弹出“安全警告”窗口，请点击“是”继续；点击“否”会取消导入。
echo.
certutil -user -addstore Root "%CER%"
if errorlevel 1 (
  echo.
  echo [未导入] 证书没有导入。
  pause
  exit /b 1
)
reg query "HKCU\Software\Microsoft\SystemCertificates\Root\Certificates\%THUMB%" >nul 2>nul
if errorlevel 1 (
  echo.
  echo [未导入] 证书没有导入。
  pause
  exit /b 1
)
certutil -user -addstore TrustedPublisher "%CER%" >nul 2>nul
echo.
echo [完成] 证书已导入当前用户，发布者“光辉龙鑫电脑”。
echo 以后在本机安装或运行 ZYERP 即可。
echo 注意：SmartScreen 首次仍可能提示，点击“更多信息”再点“仍要运行”。
echo.
pause
exit /b 0