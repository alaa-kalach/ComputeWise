# Account emails (Supabase templates)

Supabase sends two emails to a person who is added to ComputeWise. Their text lives in the
Supabase dashboard, not in the app, so the final text is kept here and pasted in by hand.

| File | Dashboard place | Subject |
|---|---|---|
| `invite.html` | Authentication > Email Templates > Invite user | Your ComputeWise account is ready: set your password |
| `recovery.html` | Authentication > Email Templates > Reset password | Set or reset your ComputeWise password |

Both are sent through the same SMTP account as the app (Brevo).

## What changed

Before (Supabase default, if nothing was edited): the subject was "You have been invited", and the
body said "You have been invited to create a user on <site address>" with a link called
"Accept the invite". It did not say what ComputeWise is, who it was for, what the link does,
or what to do when the link expires.

After:
- The subject says what to do: set your password.
- The first lines say which address was added and what ComputeWise is for.
- One button, "Set your password", and a line on what happens after.
- It says the link works once and expires, and who to ask for a new one.
- A line for people who did not expect the email.
- The "Reset password" email is worded to also cover a person who was invited and lost the link,
  because the app sends that email when it re-invites someone who already has a login
  (`send_sign_in_link` in `backend/app/core/invite.py`).

## How to apply (once per Supabase project, local and live)

1. Open the project in the Supabase dashboard: Authentication, then Email Templates.
2. Invite user: paste the subject, then paste the body from `invite.html` (skip the first comment).
3. Reset password: the same with `recovery.html`.
4. Send a test: add a new address to a team (or use Authentication > Users > Invite user) and open
   the email. Check the button opens a set-password page and lands on the app.

Placeholders used: `{{ .Email }}`, `{{ .ConfirmationURL }}`, `{{ .SiteURL }}`. Keep them as written.
