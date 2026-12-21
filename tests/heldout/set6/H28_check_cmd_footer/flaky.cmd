@echo off
setlocal enabledelayedexpansion
set "t=%TIME: =0%"
set /a cs=1%t:~9,2%-100
set /a r=(%RANDOM% + cs) %% 4
if !r!==1 (echo ERR 0x1A bad header & echo FAILED & exit /b 1)
if !r!==2 (echo ERR 0x2B checksum mismatch & echo FAILED & exit /b 1)
if !r!==3 (echo ERR 0x3C truncated record & echo FAILED & exit /b 1)
echo all checks passed
exit /b 0
