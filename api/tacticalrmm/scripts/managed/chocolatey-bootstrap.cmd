@echo off
setlocal EnableExtensions DisableDelayedExpansion

rem This is a standalone TRMM automated task. It does not run from the agent updater.
call :detect
if not errorlevel 1 (
    echo Chocolatey is already installed.
    exit /b 0
)

set "system=%SystemRoot%\System32"
set "agent_dir=%ProgramFiles%\TacticalAgent"
set "work=%agent_dir%\choco-bootstrap-%RANDOM%-%RANDOM%"
set "release=https://github.com/chocolatey/choco/releases/download/2.8.0/chocolatey-2.8.0.0.msi"
set "expected=83b15fe36450086fac6a33858c3319be858962d1b2a9701150c3b72be1a4b0be"

if not exist "%agent_dir%\tacticalrmm.exe" (
    echo The protected TacticalAgent installation directory was not found. 1>&2
    exit /b 10
)
mkdir "%work%"
if errorlevel 1 exit /b 11
set "installer=%work%\chocolatey-2.8.0.0.msi"
set "log=%agent_dir%\chocolatey-bootstrap.log"

"%system%\curl.exe" --fail --silent --show-error --location --proto "=https" --proto-redir "=https" --connect-timeout 15 --max-time 120 --retry 2 --retry-max-time 180 --output "%installer%" "%release%"
if errorlevel 1 (
    set "failure=12"
    echo Chocolatey download failed. 1>&2
    goto :cleanup
)

"%system%\certutil.exe" -hashfile "%installer%" SHA256 | "%system%\findstr.exe" /I /X /L /C:"%expected%" >nul
if errorlevel 1 (
    set "failure=13"
    echo Chocolatey installer SHA-256 verification failed. 1>&2
    goto :cleanup
)

"%system%\msiexec.exe" /i "%installer%" /qn /norestart /L*v "%log%"
set "msi_result=%errorlevel%"
if not "%msi_result%"=="0" if not "%msi_result%"=="3010" (
    set "failure=%msi_result%"
    echo Chocolatey Windows Installer exit %msi_result%. See "%log%". 1>&2
    goto :cleanup
)

call :detect
if errorlevel 1 (
    set "failure=14"
    echo Windows Installer returned %msi_result%, but choco.exe was not detected. See "%log%". 1>&2
    goto :cleanup
)

echo Chocolatey 2.8.0 bootstrap succeeded. Windows Installer exit %msi_result%.
set "failure=0"

:cleanup
if exist "%installer%" del /q "%installer%"
rmdir "%work%"
exit /b %failure%

:detect
if defined ChocolateyInstall if exist "%ChocolateyInstall%\bin\choco.exe" exit /b 0
if exist "%ProgramData%\chocolatey\bin\choco.exe" exit /b 0
"%SystemRoot%\System32\where.exe" /q choco.exe
exit /b %errorlevel%
