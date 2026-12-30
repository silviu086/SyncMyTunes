# Contributing

Bug reports, ideas and pull requests are welcome.

**Reporting a problem:** open an issue and say what you did, what you expected and what
happened, with the app version from the bottom of Settings. Never post a Client Secret, the
Google file, `tokens.json`, or the long address of a sign-in page.

**A song was matched wrongly:** give the artist, title and length on both services. That is
usually enough to add a test.

**Changing the code**

1. Follow [Install](README.md#install) in the README.
2. Make the change, with a test for it. The tests use simulated services, so they need no
   accounts.
3. Run `python -m unittest discover -s tests -t .`

Please keep to these rules:

- Never remove or change anything in a user's account without asking them first.
- Keep requests few. The services' limits are shared by everything a user does in a day.
- The sync engine uses only the Python standard library. Only the window needs Qt.
- Use the official APIs, and respect each service's terms.

By contributing you agree that your work is published under the
[GNU GPL, version 3](LICENSE).
