# Security policy

## Report a vulnerability

Do not open a public issue for a security problem. Use the **Report a vulnerability** button on the **Security** tab of this repository. This sends a private report to the maintainer.

Put these items in the report:

- The affected file or page
- The steps to reproduce the problem
- The effect that you saw

You will get a reply in 7 days.

## Rules for deployment

- Do not use the demo accounts on a server. Do not use `--seed` or `RO_SEED=1` there.
- Set `RO_SECRET_KEY` and `POSTGRES_PASSWORD` to long random values.
- Set `RO_SECURE_COOKIES=1` when the app is behind HTTPS.
- Keep API keys in `.env` only. Git ignores this file.
