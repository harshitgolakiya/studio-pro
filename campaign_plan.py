"""Explain the actual campaign operations before running local engines."""
from pathlib import Path

from campaign_checks import delivery_rules
from campaign_exports import plan_exports
from recipes import coerce_settings


def describe_plan(profile, sources):
    jobs = plan_exports(profile, sources)
    settings = coerce_settings(profile.get('settings', {}))
    rules = delivery_rules(profile)
    lines = [f'{len(jobs)} exports · a new campaign folder will be created']
    if profile.get('brief', '').strip():
        lines += ['', 'DELIVERY BRIEF', profile['brief'].strip(),
                  'The brief is a reference for review. The settings below control processing.']
    lines += ['', 'PROCESSING PLAN',
              'Originals stay unchanged. Each source and completed output is fingerprinted.',
              'Explicit export presets override the saved recipe format, quality and preset dimensions.']
    active = []
    for key, label in (('enable_resize', 'Resize'), ('enable_watermark', 'Recipe watermark'),
                       ('strip_metadata', 'Strip metadata'), ('preserve_metadata', 'Preserve metadata'),
                       ('enable_target_size', 'Target size solver'), ('grayscale', 'Grayscale'),
                       ('enable_quality_target', 'Perceptual quality target'), ('protect_quality', 'Quality floor')):
        if settings[key]: active.append(label)
    if profile.get('watermark'): active.append('Brand logo watermark')
    if settings['aspect_ratio'] != 'Original': active.append('Crop: ' + settings['aspect_ratio'])
    if settings['rotate_angle'] != '0°': active.append('Rotate: ' + settings['rotate_angle'])
    lines.append('Additional recipe operations: ' + (', '.join(active) or 'none'))
    lines += ['', 'DELIVERY CHECKS',
              'Check output hashes, readable formats, required variants, image dimensions and transparency.',
              f'File limit: {rules["max_file_mb"]:g} MB · combined output budget: {rules["max_total_mb"]:g} MB (0 = unlimited).',
              'Size limits block packaging.' if rules['enforce_limits'] else 'Size limits produce review warnings.',
              'The combined budget covers deliverable files before ZIP packaging, excluding reports.',
              'Output sizes are measured after conversion; this plan does not guarantee a target size.',
              'Visual fidelity, brand appearance and reviewer approval still need human review.',
              '', 'OUTPUTS']
    lines += [f'{Path(job["source"]).name} → {job["relative_output"]}' for job in jobs[:100]]
    if len(jobs) > 100:
        lines.append(f'… and {len(jobs)-100} more outputs; all outputs are recorded in the export receipt.')
    lines += ['', 'RECOVERY AND REVIEW',
              'Retry unfinished uses the receipt and preserves verified successful exports.',
              'Rebuild changed sources creates a new delivery, reusing verified outputs only when sources and the complete profile match.',
              'Check delivery opens the findings; Review this export creates versioned snapshots for approval.']
    return '\n'.join(lines)
