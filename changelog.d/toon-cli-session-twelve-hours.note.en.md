## Sign in to the CLI once a day

A linked session of the Toon CLI now lasts 12 hours. After that you sign in again with `toon login`. This also holds for a session you already had. It limits how long someone can still publish after leaving the organisation: at most 12 hours after their last login. If you publish automatically from GitHub or Forgejo Actions, you do not have to do anything: those use no CLI session.
