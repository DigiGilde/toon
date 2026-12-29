## Get notified of new feedback

You no longer have to check for new feedback on your site yourself. Toon can let you know in three ways:

- **Email:** turn it on in your "Profile" for all your sites, on the "Settings" tab of a group, or on the "Feedback" tab of a site, under "Feedback settings". The choice is only for you. What you choose for a site comes before the choice for its group and on your profile.
- **Mattermost:** an administrator connects a channel to a group or site, on the same tabs. "Send test message" shows at once whether it works. For a site you can also do this from the terminal, with `toon site mattermost`. You need to be allowed to make incoming webhooks in Mattermost.
- **GitHub:** a workflow in the repository of your site keeps one issue up to date with how much feedback is open. Once everything is resolved, the issue closes by itself. You copy the workflow from [the documentation](https://github.com/DigiGilde/toon/blob/beta/docs/publishing.md#open-feedback-in-a-github-issue).

Do you work with Claude? Ask it to set up Mattermost or the GitHub issue with you.

A notification never holds the text of the feedback. You read that in Toon. Email and Mattermost send at most one message per site every ten minutes. If you do not see those choices, the organisation that runs Toon has not set them up yet.
