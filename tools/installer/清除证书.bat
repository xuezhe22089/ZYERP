@echo off
chcp 65001 >nul
setlocal
set "THUMB_NEW=4FC36E9A04BD33202B0F6757FF4B7D8C310251B7"
set "THUMB_OLD=75D497C0531B8FF57C6C4180105BB16C3C185AB4"
for %%T in (%THUMB_NEW% %THUMB_OLD%) do (
  certutil -user -delstore Root %%T >nul 2>nul
  certutil -user -delstore TrustedPublisher %%T >nul 2>nul
  certutil -user -delstore My %%T >nul 2>nul
)
net session >nul 2>&1
if not errorlevel 1 (
  for %%T in (%THUMB_NEW% %THUMB_OLD%) do (
    certutil -delstore Root %%T >nul 2>nul
    certutil -delstore TrustedPublisher %%T >nul 2>nul
  )
)
echo [完成] 已清除当前用户和本机的 ZYERP 自签名证书（原本未安装则无变化）。
echo 如需手动核对，可在运行框输入 certmgr.msc，查看“受信任的根证书颁发机构”和“受信任的发布者”。
echo.
pause
exit /b 0