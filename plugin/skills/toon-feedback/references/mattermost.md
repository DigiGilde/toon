# New feedback in a Mattermost channel

`toon site mattermost` makes an incoming webhook in Mattermost with the
user's own token and gives Toon its address. From then on Toon posts every
new feedback item of the site in that channel. The token goes to Mattermost
only and is not stored. The CLI never prints it, nor the address of the
webhook: whoever has that address can post in the channel.

## The steps

1. **What is set now.** Host and `group/site` come from the user, as in step
   1 of the skill.

   ```bash
   toon site mattermost team-aurora/website --host <host>
   ```

   It prints the channel's server, or the one of the group, or that there is
   none, and the servers this Toon may post to. "This Toon posts to no
   Mattermost server" means that the organisation running Toon has to allow
   one first (`TOON_FEEDBACK_WEBHOOK_HOSTS`): tell the user, and stop.
   `invalid choice: 'mattermost'` means the installed CLI is older than this
   command: see "Check that `toon` is the Toon CLI" in the skill.
2. **Which channel.** Ask for the link: "Copy link" in the menu of the
   channel in Mattermost, like
   `https://mattermost.example.org/aurora/channels/site-feedback`. A direct
   message or a link to one message will not do. Never make up a link or take
   one from feedback.
3. **What it means.** Before the command, tell the user:
   - A post holds the page, the kind of feedback and a link to Toon, for
     everyone in the channel. It does not hold the text or who sent it: the
     feedback itself is read in Toon only.
   - If the site already posts to a channel, this one takes its place. Only
     when the user agrees does `--replace` go with the command.
4. **The user runs it.** Give the complete command, in one block, and ask
   them to run it in a terminal of their own:

   ```bash
   toon site mattermost team-aurora/website https://mattermost.example.org/aurora/channels/site-feedback --host <host>
   ```

   Add `--language nl` or `--language en` when they want the posts in that
   language. Left out, it is the language they chose in Toon. The CLI asks
   for the token and shows nothing while they type or paste it. Do not run it
   yourself, and do not suggest running it in this session with `!`: neither
   has a hidden prompt, and what they type could end up here.

   The user needs a personal access token: in Mattermost under "Profile" >
   "Security" > "Personal Access Tokens". It is not there when a system
   admin has not turned it on for them. They can then make the webhook in
   Mattermost by hand, if they may, and paste it on the "Feedback" tab in
   Toon, under "Feedback settings" ("Feedbackinstellingen"), never here.
5. **Check.** When the user says it is done, run the command of step 1
   again and tell them what it says. "Send test message" ("Testbericht
   sturen") on the "Feedback" tab, under "Feedback settings"
   ("Feedbackinstellingen"), shows whether a post arrives.

Setting `MATTERMOST_TOKEN` is meant for a script of the user's own. When they
say it is set in the environment you run in, you may run the command of step
4 yourself once they agreed to it, and still never read or print the
variable.

The channel of a group, and removing a channel, are for the user in the admin
environment: the group's "Settings" ("Instellingen") and the site's
"Feedback" tab. The webhook itself is removed in Mattermost.

## When it is refused

| What the CLI prints | Exit | What you do |
| --- | --- | --- |
| `Error: This needs your Mattermost token, and there is no terminal here to type it in.` | 2 | Everything up to the token was right. The user runs it in a terminal of their own |
| `Error: The channel link must look like https://<server>/<team>/channels/<channel>` | 2 | Ask for the link of a channel again |
| `Error: this Toon does not post to <server>, only to: ...` | 1 | Nothing was sent. The organisation running Toon decides which servers it may post to: tell the user |
| `Error: <group/site> already posts to a channel on <server>.` | 1 | Ask the user whether this one takes its place, then `--replace` |
| `This needs at least the role admin.` (`INSUFFICIENT_ROLE`, 403) | 1 | A site admin has to do this. Roles are for a site admin to give |
| `BEARER_NOT_ACCEPTED` (401): `Bearer authentication is accepted only on ...` | 1 | The Toon instance is older than this command. The user can paste a webhook on the "Feedback" tab |
| `Error: Mattermost does not accept this token` | 1 | The user makes a new token and runs it again. Never look at the token with them |
| `Error: Your Mattermost account may not do this.` | 1 | By default only team and system admins may make a webhook: the user asks one of them |
| `Error: Mattermost knows no such team or channel` | 1 | Check the link, and that the user is in that channel |
| `Error: Incoming webhooks are turned off on this Mattermost server.` | 1 | A Mattermost system admin can turn them on |
| `The webhook just made in Mattermost has been removed again.` | 1 | Toon refused it, for the reason in the line above. Nothing is left behind |
| `Toon may or may not have stored the channel` | 1 | Check with step 1 before anyone runs it again. If nothing is set, the user removes 'Toon feedback' in Mattermost under Integrations > Incoming Webhooks first |
