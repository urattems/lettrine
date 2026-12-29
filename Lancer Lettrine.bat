@echo off
rem =========================================================================
rem  Lettrine : double-cliquer pour ouvrir l'interface.
rem  On peut aussi glisser une liste d'invites (Excel, CSV, TXT ou JSON) sur ce fichier.
rem  Premiere fois : verifie Python (3.11 ou plus), propose de l'installer,
rem  prepare l'environnement (.venv) et les bibliotheques. Ensuite : demarre direct.
rem =========================================================================
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title Lettrine

rem --- 0. lance depuis le ZIP sans l'extraire ? --------------------------------
rem  Windows ouvre alors une copie partielle dans un dossier temporaire : rien ne marcherait.
set "ICI=%~dp0"
set "DANS_ZIP="
if not exist "lettrine_app.py" set "DANS_ZIP=1"
if not exist "requirements.txt" set "DANS_ZIP=1"
echo "%ICI%" | findstr /i /c:".zip" >nul && set "DANS_ZIP=1"
if defined TEMP call set "RESTE=%%ICI:%TEMP%=%%"
if defined TEMP if /i not "%RESTE%"=="%ICI%" set "DANS_ZIP=1"
if defined DANS_ZIP (
    echo.
    echo  Lettrine est lance depuis le fichier ZIP, sans avoir ete extrait.
    echo.
    echo  Extrais d'abord le dossier :
    echo    1. ferme cette fenetre ;
    echo    2. clic droit sur le fichier .zip telecharge, puis "Extraire tout..." ;
    echo    3. ouvre le dossier extrait et double-clique sur "Lancer Lettrine.bat".
    echo.
    pause
    exit /b 1
)

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import marque_places" >nul 2>&1
    if errorlevel 1 (
        echo L'environnement .venv est incomplet : on le termine.
        set "PY=.venv\Scripts\python.exe"
        goto bibliotheques
    )
    rem bibliotheques a jour ? (requirements.txt change apres une mise a jour de Lettrine)
    fc /b requirements.txt ".venv\requirements_installees.txt" >nul 2>&1
    if not errorlevel 1 goto lancer
    echo Nouvelle version de Lettrine : mise a jour des bibliotheques...
    set "PY=.venv\Scripts\python.exe"
    goto bibliotheques
)

rem --- 1. trouver un Python 3.11 ou plus recent ------------------------------
set "PY="
set "TEST=import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
for %%V in (3.13 3.14 3.15 3.12 3.11) do (
    if not defined PY (
        py -%%V -c "%TEST%" >nul 2>&1 && set "PY=py -%%V"
    )
)
if not defined PY (
    python -c "%TEST%" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    for %%D in ("%LOCALAPPDATA%\Programs\Python\Python313" "%LOCALAPPDATA%\Programs\Python\Python312" "%ProgramFiles%\Python313" "%ProgramFiles%\Python312") do (
        if not defined PY if exist "%%~D\python.exe" set PY="%%~D\python.exe"
    )
)
if defined PY goto creer_venv

rem --- 2. pas de Python : proposer de l'installer (rien sans accord) ---------
echo.
echo  Lettrine a besoin de Python 3.11 ou plus recent, et il n'est pas installe.
echo.
echo  Je peux l'installer pour toi avec la commande officielle de Windows :
echo      winget install -e --id Python.Python.3.13
echo  (ou bien : https://www.python.org/downloads/ , cocher "Add python.exe to PATH")
echo.
set "REPONSE="
set /p "REPONSE=Installer Python 3.13 maintenant ? (o/n) : "
if /i not "%REPONSE%"=="o" (
    echo.
    echo Rien n'a ete installe. Installe Python, puis relance ce fichier.
    pause
    exit /b 1
)
winget install -e --id Python.Python.3.13 --accept-package-agreements --accept-source-agreements
if errorlevel 1 (
    echo.
    echo L'installation par winget n'a pas abouti. Installe Python depuis https://www.python.org/downloads/
    echo puis relance ce fichier.
    pause
    exit /b 1
)
rem le PATH de cette fenetre n'est pas encore a jour : on cherche Python a sa place habituelle
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined PY if exist "%ProgramFiles%\Python313\python.exe" set PY="%ProgramFiles%\Python313\python.exe"
if not defined PY (
    py -3.13 -c "%TEST%" >nul 2>&1 && set "PY=py -3.13"
)
if not defined PY (
    echo.
    echo Python est installe. Ferme cette fenetre et relance "Lancer Lettrine.bat".
    pause
    exit /b 0
)

rem --- 3. l'environnement Python de Lettrine (dossier .venv, une seule fois) ---
:creer_venv
echo.
echo Premiere utilisation : preparation de Lettrine (quelques minutes, une seule fois)...
echo Python utilise : %PY%
%PY% -m venv .venv
if errorlevel 1 goto erreur_venv
set "PY=.venv\Scripts\python.exe"

:bibliotheques
"%PY%" -m pip install --disable-pip-version-check --log ".venv\pip_installation.log" -r requirements.txt
if errorlevel 1 goto erreur_pip
copy /y requirements.txt ".venv\requirements_installees.txt" >nul

rem --- 4. lancer l'interface ----------------------------------------------
:lancer
echo.
echo Lettrine s'ouvre dans une fenetre. Laisse cette console ouverte pendant que tu l'utilises ;
echo elle se ferme toute seule apres la fermeture de la fenetre Lettrine.
".venv\Scripts\python.exe" lettrine_app.py %1
if errorlevel 1 (
    echo.
    echo Lettrine s'est arrete sur une erreur : voir le message ci-dessus.
    pause
)
exit /b 0

:erreur_venv
echo.
echo Impossible de creer l'environnement Python (.venv). Voir le message ci-dessus.
pause
exit /b 1

:erreur_pip
echo.
echo  L'installation des bibliotheques a echoue. Le message d'erreur de pip est juste au-dessus
echo  (le detail complet est dans .venv\pip_installation.log).
echo.
echo  Causes frequentes :
echo   - pas de connexion internet (ou un proxy d'entreprise) : reconnecte-toi puis relance ;
echo   - "No matching distribution" : ta version de Python est trop recente ou en 32 bits ;
echo     installe Python 3.13 64 bits : https://www.python.org/downloads/windows/
echo   - "Permission denied" / "Acces refuse" : un antivirus bloque ; ferme les autres fenetres
echo     Lettrine et relance.
echo  Relance ce fichier pour reessayer : ce qui est deja telecharge est garde.
pause
exit /b 1
