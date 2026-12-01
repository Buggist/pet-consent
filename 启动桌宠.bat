@echo off
rem Launcher: prefer the packaged onedir build, else fall back to run.bat.
rem
rem Why explorer.exe: DSH runs each command inside a Windows job object, so a
rem pet started directly from the agent dies together with DSH. Explorer lives
rem outside that job, so it spawns the pet with no tie to DSH and the pet keeps
rem running after DSH is closed. Starting it twice is harmless: the single
rem instance guard just re-shows the pet that is already running.
cd /d "%~dp0"

if exist "dist\DSHPetConsent\DSHPetConsent.exe" goto packaged
if exist "run.bat" goto source
echo Neither dist\DSHPetConsent\DSHPetConsent.exe nor run.bat is here.
exit /b 1

:packaged
explorer.exe "%CD%\dist\DSHPetConsent\DSHPetConsent.exe"
rem Explorer always looks successful, so wait and check the process list.
ping -n 5 127.0.0.1 >nul
tasklist /fi "imagename eq DSHPetConsent.exe" 2>nul | find /i "DSHPetConsent.exe" >nul
if errorlevel 1 start "" "%CD%\dist\DSHPetConsent\DSHPetConsent.exe"
exit /b 0

:source
explorer.exe "%CD%\run.bat"
exit /b 0
