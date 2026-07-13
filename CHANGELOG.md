# Changelog

## 2.1.3 - 2026-07-13

- Required every report to compare the run date with the immediately preceding calendar date.
- Loaded both dates from the active slot folder and archive, allowing a corrected report to reuse already archived screenshots.
- Failed clearly when either date lacks a complete screenshot group instead of falling back to older data.

## 2.1.2 - 2026-07-13

- Fixed baseline selection to use the most recent earlier complete screenshot group from both the active slot folder and its archive.
- Archived an active-folder baseline after successful analysis so stale screenshot groups cannot become the next current group.

## 2.1.1 - 2026-07-13

- Added per-slot customizable Feishu notification text with live preview and `{slot}`, `{date}`, and `{time}` placeholders.
- Updated the Windows build pipeline to derive installer names and executable version resources from the root `VERSION` file.

## 2.1.0 - 2026-07-13

- Added a Windows desktop shell with embedded WebView2, system tray controls, single-instance handling, and graceful shutdown.
- Added per-user installation, visible Documents storage, private LocalAppData state, and first-run legacy migration.
- Added storage location APIs and dashboard controls for opening and copying application folders.
- Added reproducible PyInstaller and Inno Setup build scripts plus Windows installer release artifacts.

## 2.0.0 - 2026-07-13

- Redesigned the local dashboard with overview, schedule, model, Feishu, and run-history workspaces.
- Added Windows native folder selection, folder readability/writability checks, and screenshot-group completeness inspection.
- Added multiple daily run times per slot, next-run summaries, startup catch-up for the latest missed run, and duplicate-run protection.
- Added versioned SQLite migrations that preserve existing slots, model profiles, Feishu targets, reports, and run history.
- Added global default models with per-slot overrides, provider presets, remote `/models` discovery, and timed text/vision tests.
- Split Feishu configuration into reusable application bots and chat groups, with per-slot multi-target routing.
- Reused each bot's token and uploaded report files across its groups, while continuing after individual send failures.
- Added run trigger, planned time, duration, artifact, snapshot, and log-detail views.
- Added responsive layouts, accessible focus states, reduced-motion support, loading states, dialogs, notices, and mobile navigation.
- Expanded the automated test suite to cover migrations, multi-time scheduling, folder inspection, catch-up behavior, multi-chat delivery, and concurrency guards.
- Updated the Windows project switch messages for a consistent English launcher experience.

## 1.0.0 - 2026-07-01

- Added a local FastAPI web app for multi-slot Pinduoduo screenshot analysis.
- Added scheduled analysis for folders such as `10.30`, `16.00`, and `23.45`.
- Added OpenAI-compatible multimodal model configuration and connectivity testing.
- Added Feishu bot configuration and test sending.
- Added HTML deep report and summary report rendering.
- Added screenshot group detection, archive planning, report history folders, and run records.
- Added editable slot management UI with folder creation and run-time updates.
- Added project launcher switch for start/stop from a double-clickable file.
- Added unit tests for snapshot detection, metric analysis, and app smoke checks.
