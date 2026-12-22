# The Telegram bot

The Logistics Tracker has a Telegram bot. Once you have linked your Telegram account to your Logistics Tracker account you can look things up, ask for equipment, and (if you want and your role allows) approve, hand over and record returns, all from Telegram, and you get every notification the site emails you as a Telegram message too. This guide is for the people who use it. The design is in `backend/apps/telegram/AGENTS.md`; the operator's guide is `deploy/gcp/README.md`, section 16 ("Telegram bot"). The bot can be hosted in two ways, on Telegram Serverless or as a webhook from Telegram straight to the site (section 17); what you see and do is the same in both.

**The bot only talks to people who have linked their account.** Anyone else who writes to it gets a few words telling them to link, and nothing else. It does nothing in group chats.

## Linking your Telegram account

Open **Profile** on the site and find the **Telegram** card. There are three ways; any one will do.

1. **Log in with Telegram.** Press the button, read the short note that opens, then continue to Telegram and approve it there: you come back linked. On Telegram's screen **switch on Allow Messages** (it starts off): that is what lets the bot write to you first, so notifications can start at once. If you leave it off you are still linked, but open the bot and press **Start** afterwards, or it cannot message you.
2. **Get a code from the bot.** Press *Open the bot to get a code*, press **Start** in Telegram, and the bot sends you an 8-digit code. Type it on the site within 10 minutes.
3. **Start in Telegram.** Send `/link` to the bot. It gives you a code; type it on your Profile page within 10 minutes.

With a code, the site **shows you which Telegram account it belongs to** before it links anything. Check it is yours, then confirm. Once you are linked, the bot's first message has two buttons: **Open the menu**, and **How do I switch on Read and act?**, which explains where to choose it. **Never give a code to anyone**, not even someone who says they are from the Operations Support Committee: it would let them connect *their* Telegram to *your* account.

A Telegram account can be linked to one person, and a person can link one Telegram account. To use another, unlink first.

### Your Telegram username on your profile

The username you typed on your profile (`@example`) is shown as **Verified** only while it is the username of the Telegram account you linked.

- If you left it blank, linking **fills it in** for you.
- If you typed a different one, the site asks which to keep: Telegram's, or your own. Keeping your own is fine, it simply stays unverified.
- If your Telegram account has no username, it links anyway and your typed handle is left as it is.
- If you rename yourself in Telegram, a verified handle follows the new name.

## What the bot can do

Send `/help` in the chat for the list that fits your role. In short:

| Command | What it does |
|---|---|
| `/loans` | Your committees' open loans (`/loans overdue`, `/loans all`). Tap one to open it. |
| `/loan LN-00001` | One loan: what, who, when, and what you can do with it. Or send `/loan` on its own, and the bot asks for the reference. |
| `/storage`, `/storage ST-00001`, `/stored` | Open storage requests, one request, and what is in the store room now. |
| `/find table` | Look for equipment and see how many are available. Or send `/find` on its own: the bot asks what you are looking for, and your next message is the search. |
| `/dashboard` | What needs attention. |
| `/request` | Ask for equipment or storage, step by step. At the end you see the whole request, and a **Change** button for each answer: tap one to answer that question again, and the rest stay. |
| `/me` | Who the bot thinks you are, your role and what it may do for you. |
| `/menu` | The same list as `/help`, with buttons for what you can do: My loans, Storage, Find equipment, Needs attention and, with Read and act, Request. Every card and list has a **◀ Menu** button back to it. |
| `/cancel` | Stop what you were in the middle of. |
| `/unlink` | Disconnect this Telegram account. |

You can also type a reference on its own, such as `LN-00001`, and the bot opens it.

You only see what you could see on the site: your own committees' loans and storage, unless your role lets you see everyone's. Contact details (phone numbers and email addresses) are not shown in the bot; open the record on the site for those.

## Making changes: Read only, or Read and act

By default the bot is **read only**: it can look things up and nothing else. To let it make changes for you, open the **Telegram** tab of your **Profile** page and choose **Read and act**. You can switch back whenever you like, and the bot tells you in the chat whenever this changes.

With Read and act the bot can do what **your role** allows on the site, no more: members can ask for equipment and cancel their own requests; Operations Support Committee staff can also approve, reject, hand over, record returns and complete storage requests. It never edits equipment, lists, people, roles or settings.

**Every change asks you to confirm first.** The bot shows what it is about to do, with the record's details, and two buttons that say what they do, such as **Yes, approve** and **No, go back**. Nothing happens until you press the Yes button (within 10 minutes). The changes are on the site's record under your name, marked *via Telegram*, and the same emails go out as if you had done it on the site.

Operations Support Committee staff also get **Approve** and **Reject** buttons under a "new request" alert. Pressing one starts the same step, with the same confirmation.

## Notifications on Telegram

Everything the site would email you, you also get on Telegram: loan updates and reminders, storage updates and reminders, and (for staff) new requests, stock alerts and the weekly digest. In **Settings, Notifications** you choose, for each kind, whether you want it by email, on Telegram, both or neither. Each message from Telegram also has a **🔕 Turn off** button for its kind: pressing it switches that kind off on Telegram only (the email choice is not changed), and the reply offers **🔔 Turn back on**.

Reminders before something is due, removal reminders and the weekly digest arrive **silently**: no sound or buzz, but they stay in the chat to read later. Overdue loans, new requests, decisions and stock alerts make a sound. A Telegram message is a **short summary**: the reference, committee, items and dates, and a button to open the record on the site. It leaves out contact details and the long notes people typed (a long reason is cut short). Telegram chats are stored on Telegram's servers and are not end-to-end encrypted, which is why.

If you block the bot, delete the chat or have never opened it, Telegram refuses the message; the Telegram tab of your Profile page says "The bot can't message you yet". Open the bot and press Start (or write anything to it).

## If something is wrong

| What you see | What it means |
|---|---|
| The bot answers "I only work for people who have linked their account" | This Telegram account is not linked. Link it from your Profile page. |
| "That code is wrong or has expired" | Codes last 10 minutes and are used once. Ask for a new one. Five wrong tries end a code, and too many tries in a row make you wait. |
| "That Telegram account is already linked to someone else" | Someone linked it before. Unlink it there, or ask the Operations Support Committee, who can end a link. |
| "To do this from Telegram, switch on Read and act" | You are on read only. Change it on your Profile page. |
| "That is not possible now" or "Your role does not include that" | The record has moved on, or your role does not allow it: the same as on the site. |
| "That has expired or was already used" on a button | A confirmation lasts 10 minutes and works once. Start the step again. |
| The bot does not answer at all | You may be writing too fast (a few dozen messages a minute is the limit), or the bot has been switched off by an administrator. |
| "Your Logistics Tracker account is not active" | Your account has been deactivated. Ask the Operations Support Committee. |

## Safety

- The bot acts **as you, with your current role**: if your role changes or you are deactivated, it changes with it at once.
- A stolen phone or hijacked Telegram account can only **look things up** unless you chose Read and act. If your Telegram is lost or hijacked, **unlink it** on your Profile page (or send `/unlink` from the account, or ask an administrator), and change your Telegram password and two-step verification.
- The site never asks for your password in Telegram, and the bot never will.
- Changes made through Telegram appear in the audit log as *via Telegram*.

## Limits

Codes: 8 digits, 10 minutes, one use; five wrong tries end a code that was started on the site, and ten tries in fifteen minutes is the most anyone gets, whichever way the code came. A confirmation: 10 minutes, one use. A guided request is forgotten after 15 minutes of silence. The bot answers about 30 messages a minute per person. At most one Telegram account per person.
