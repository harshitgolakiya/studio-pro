# Desktop release acceptance

Record the version, commit, installer SHA256, Windows version, and results for
each release. Run these checks with the installed application in a fresh user
profile. Source tests and a successful installer build alone do not complete
this check.

- Install, launch, and open Compress images from the home screen.
- Convert a JPEG, a transparent PNG, and an animated GIF to WebP. Open the
  actual output files; check dimensions, transparency, and animation timing.
- Test quality 20, 50, 80, and 100. Compare the original and output in the app.
- Convert two files with the same name from different folders. Repeat with
  existing output files and overwrite disabled; verify every output survives.
- Enable a resize and watermark in More settings. Return to the compact view;
  confirm the active settings are disclosed and the output matches them.
- Include a corrupt image among valid files; verify the rest finish and retry
  targets only failures. Cancel a batch and check for incomplete output files.
- Open the output from the completion screen. Move an output and verify the
  app reports the missing file clearly.
- Restart and check remembered preferences. Try drag and drop and both themes.
- Run installed conversions with networking disabled. Verify model setup and
  optional online actions describe their network use accurately.
- Uninstall and confirm the application closes and its shortcuts are removed.

For a full Studio release, also run the packaged engine smoke report described
in AGENCY_STUDIO.md and retain its JSON with the installer hash.
