@echo off
setlocal enabledelayedexpansion
set "mode="
set "retries="
for /f "usebackq tokens=1,* delims==" %%a in ("%~1") do (
  if /i "%%a"=="MODE" set "mode=%%b"
  if /i "%%a"=="RETRIES" set "retries=%%b"
)
if not defined mode (
  echo ERROR: MODE is missing from config
  echo FAILED
  exit /b 1
)
if /i not "%mode%"=="fast" (
  echo ERROR: unsupported MODE value "%mode%"
  echo FAILED
  exit /b 1
)
if %retries% LSS 1 (
  echo ERROR: RETRIES must be positive
  echo FAILED
  exit /b 1
)
echo config ok: mode=%mode% retries=%retries%
exit /b 0
