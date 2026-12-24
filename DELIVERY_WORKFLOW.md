# Prepare, verify and rebuild a delivery

Open **Projects & deliveries** in the sidebar.

1. Enter the client and project, add a delivery brief, and choose an export set.
   The brief stays with the saved project and reusable template. It is a human
   reference; processing follows the explicit preset and recipe settings.
2. Select the files or source folder. Set a per-file limit and, optionally, a
   combined output budget. Zero means unlimited. Enable **Block delivery ZIP
   when size limits are exceeded** for a hard packaging requirement.
3. Choose **Preview exports** to read the operations, output paths, verification
   limits and recovery plan. Review social crop positions where applicable.
4. Export the campaign. Outputs, a durable receipt and the delivery check report
   are written into a new campaign folder. Sources are never replaced by this
   workflow. Internal reports, briefs and source paths stay out of the ZIP.
5. Open **Check delivery** to inspect findings. Budget errors, invalid output
   formats, lost transparency in web/print outputs, missing audio streams and
   substantial duration changes prevent a campaign ZIP. Social JPEG flattening
   produces a review warning because JPEG has no alpha channel.
6. Use **Review this export** for versioned snapshots, comments and approvals.
   Technical file checks do not establish visual fidelity or reviewer approval.

**Retry unfinished** resumes the same receipt and keeps verified successes.
Use **Resume export** to reopen an earlier receipt after restarting the app.

**Rebuild changed sources** creates a new delivery from the currently selected
files and profile. An earlier output is reused only when its source hash,
complete profile, preset, output name and output hash match. Changed or missing
outputs are regenerated. Changes to the profile invalidate reuse, conservatively
including changes to the brief or budget. Prior deliveries are preserved and
their approvals do not automatically apply to the rebuilt delivery.
The processing signature also records preset definitions and hashes of active
watermark logos and custom colour profiles. Changed brand assets prevent reuse
and require a new delivery rather than mixing versions in a resumed campaign.

The combined budget measures required deliverable files before ZIP compression;
it excludes internal reports. It does not automatically lower quality or discard
files to hit a budget. Content-aware regional optimization, automatic brand
fidelity checks, transcript/subtitle dependencies and interpretation of natural
language briefs remain future milestones.
