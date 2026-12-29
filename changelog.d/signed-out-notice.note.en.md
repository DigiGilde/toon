## Signing in again in the admin and the CLI

- **In the admin:** if your session has ended when you save something, you now see that you are no longer signed in. "Sign in again" opens the login in a new tab. What you typed is still there afterwards.
- **In the CLI:** a linked session now lasts 12 hours. After that you sign in again with `toon login`. This also holds for a session you already had. It limits how long someone can still publish after leaving the organisation: at most 12 hours after their last login.

If you publish automatically from GitHub or Forgejo Actions, you do not have to do anything. Those use no CLI session.
