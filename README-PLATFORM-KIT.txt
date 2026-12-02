PCAI PLATFORM KIT v1.0  (ICP Capstone, 1 Dec 2026)
=================================================
Purpose: update your group repo to the latest Configure PCAI.cmd.
After this, Step 1B prompt 7 asks "Authentication: ... [platform]".
No Keycloak questions.

This kit does NOT contain:
  - app\          (your group's code stays as it is)
  - Chart.yaml    (your group's name/version stay as they are)
  - .local\       (no keys, no secrets)

DO THIS ONCE - GROUP ADMIN, WORKING FOLDER (where you edit the app)
-------------------------------------------------------------------
1. Download PCAI-Platform-Kit-v1.0.zip to Downloads.
2. Right-click the zip -> Extract All -> Extract.
3. PowerShell:

   $KIT = "$env:USERPROFILE\Downloads\PCAI-Platform-Kit-v1.0\PCAI-Platform-Kit-v1.0"
   cd <your Working folder>
   Copy-Item "$KIT\*" . -Recurse -Force
   Copy-Item "$KIT\.gitignore","$KIT\.dockerignore","$KIT\.gitattributes" . -Force
   Remove-Item .\README-PLATFORM-KIT.txt

4. Check (both must pass):

   Select-String scripts\workshop.py -Pattern "Authentication: platform" -Quiet
   # -> True
   Select-String Dockerfile -Pattern "^FROM"
   # -> FROM harbor.htp-ai-ai-application.awanheitech.local/library/python:3.13-slim

5. Send to GitHub:

   git status
   git add -A
   git commit -m "Update PCAI platform kit v1.0 (platform SSO)"
   git push

BUILD FOLDER (C:\Capstone26\<app>)
----------------------------------
6. cd C:\Capstone26\<app>
   git pull
7. Run Step 1B: & '.\Configure PCAI.cmd'
   Prompt 7 shows [platform] -> press Enter.

If Configure was run before with the old pack: answers are kept in .local\.
Just rerun Configure PCAI.cmd and press Enter to keep each saved value.

Problems? Contact the admin (Ahmad).
