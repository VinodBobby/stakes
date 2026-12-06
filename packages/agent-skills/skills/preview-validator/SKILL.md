---
name: preview-validator
description: Use to validate a pull request's deployed preview in a browser after its preview deployment is ready.
metadata:
  owner: stakes
---

# Stakes PR Preview Validator

Validate behavior in the pull request's deployed preview. This is a separate runtime check from static code review.

## Locate and scope the preview

- Wait for the PR preview deployment to report ready, then use the URL supplied by that deployment or the PR's deployment checks. Do not construct or guess a URL.
- Read the PR description and diff to identify affected routes and user-visible behavior. Check the smallest useful set of routes and interactions.
- If no preview URL, browser, or required test account is available, report the exact missing prerequisite and stop; do not substitute production.

## Validate safely

- Use an available browser/runtime tool to open the preview and inspect the actual page, console, and relevant network behavior.
- Use only designated preview/test accounts and safe test data. Never place real trades, change production data, or expose credentials in output.
- Avoid irreversible actions. If the flow requires a write, keep it within the preview's disposable/test context and confirm the action is safe before proceeding.
- Check loading, empty, error, and success states when the change affects them. For visual changes, inspect the relevant viewport and interaction states.
- Do not infer success from a page loading alone. Verify the behavior named by the PR and note any paths that could not be exercised.

## Report

Return the preview URL, routes and behaviors checked, observed failures with evidence, and unverified areas. Do not edit source files or treat this report as a substitute for the code review or CI checks.
