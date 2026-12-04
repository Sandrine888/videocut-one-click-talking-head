@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
set "PATH=%ROOT%tools\git\cmd;%ROOT%tools\git\usr\bin;%PATH%"
cd /d "%ROOT%videocut-one-click-talking-head-main"

echo ============================================
echo  把本地提交推送到 GitHub 的 e 分支
echo ============================================
echo.
git status -sb
echo.
echo 开始推送……
echo.
git push origin e
set "CODE=%ERRORLEVEL%"
echo.
if "%CODE%"=="0" goto ok

echo --------------------------------------------
echo  没推上去。看是哪一种：
echo.
echo  [需要登录] 提示 Username / Password 时：
echo      Username 填 Sandrine888
echo      Password 填 GitHub Token（ghp_ 开头，不是账号密码）
echo      没有 Token？浏览器打开 https://github.com/settings/tokens
echo      点 Generate new token (classic)，勾选 repo，复制生成的 ghp_ 串
echo      贴一次就行，之后本机记住了。
echo.
echo  [连不上] 提示 Failed to connect / Connection was reset：
echo      是网络问题（github.com 时通时断），过几分钟再双击这个文件重试。
echo.
echo  [已是最新] 提示 Everything up-to-date：说明已经推过了。
echo --------------------------------------------
goto end

:ok
echo ============================================
echo  推送成功！打开 https://github.com/Sandrine888/videocut-one-click-talking-head/tree/e
echo  应该能在 videocut 目录里看到 verify.py
echo ============================================

:end
echo.
pause
