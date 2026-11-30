# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem.

Report it privately through GitHub instead: open the repository's
**Security** tab and choose **Report a vulnerability**. Include what you
found, how to reproduce it and the version or commit you tested.

You will get an answer within a week. Once a fix is ready, the report is
published as a security advisory with credit to you, unless you ask
otherwise.

## Supported versions

EffortLens is early software. Only the latest release and the `main` branch
receive security fixes.

## Scope

EffortLens handles support ticket text and connects to Zendesk, Slack and
language model providers. Problems that matter most here:

- Ticket text, personal data or secrets leaking to logs, the web UI, Slack
  or a model provider when they should not
- Bypassing webhook signature checks, sign-in or role checks
- Gaps in personal data masking that a model provider would see

Never put real customer data or real API keys in a report.
