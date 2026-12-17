# Privacy

This is what the bot's privacy note (`PRIVACY_NOTE` in `src/bot.py`) says in `/start` (to new users) and `/help`, kept here so a landing page can say the same thing. The bot words it in the first person ("I store your Telegram id…"); here it is in the third person, with the same claims. The address below is the one set in `src/bot.py` (`CONTACT_EMAIL`); change both together.

**Your data**
- ScrollPing stores your **Telegram id**, the **novels you follow** and your **settings**.
- It does **not** store your name or your phone number.
- If you send feedback with `/feedback`, ScrollPing keeps the **message** (up to 1000 characters) but **not your Telegram id**: the id is removed from the message at the end of the day you sent it (00:00 UTC).
- `/stop` deletes everything.
- After you delete your account, your Telegram id is kept for **about a day**, so that you cannot sign up again straight away.
- Telegram ids that were **banned** for abuse are kept so they cannot come back.

Questions or abuse reports: contact.scrollping@gmail.com
