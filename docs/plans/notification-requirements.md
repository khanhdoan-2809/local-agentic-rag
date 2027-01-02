# Notifications: requirements

Status: **requirements only, nothing built.** Written 2027-01-02, from the working tree on top of `d35fa32`.
Waiting for your answers in [section 9](#9-decisions-please-confirm).

## 1. In short

Today the app can't tell anybody anything. A result, a failure or a changed account is visible only to
someone who looks at the right page at the right moment. This file says what a notification system must do
here, how well, and in which order.

**Recommendation:** build it small, in PostgreSQL, in three phases. Each one is useful without the next.

| Phase | You get | It needs |
|---|---|---|
| **1. In the app** | A bell with a list on both pages: ingest results, changes to your account, risky admin actions | New tables. No AWS, no new package |
| **2. Email** | The important ones by email, settings per user, and a page that shows why an email didn't arrive | The go-live (M7), a domain, Amazon SES |
| **3. Operator alerts** | You hear about it when the chat server is silent | Phase 2 |

**Phase 1 alone is not enough for account security:** a thief who is logged in as you sees the same list,
and can mark it as read. Only a message outside the app reaches the real owner.

Three words, because the code already uses one of them:

| Word | Means |
|---|---|
| **Notification** | One thing that one person should know. Saved, with a read mark |
| **Notice** | The short "it worked" message in the corner of the portal (`web/admin/src/lib/notices.ts`). Exists already, is not saved |
| **Alert** | Something is broken, for the person who runs the servers. Not for users |

## 2. The problem today

| What happens | Who should know | What they get today |
|---|---|---|
| An ingest finishes or fails. The whole folder took 27 minutes on 2026-12-31 | The admin who started it | The chat page asks every second, about 1,600 times for that run. The job's ID is only in the page's memory: after a reload the result is gone ([Documents.tsx](../../web/chat/src/components/Documents.tsx)) |
| A file had no readable text, so ingest **removed it from the index** | The same admin | Counted as `skipped`, but the page doesn't show that number |
| A file is no longer on disk, so ingest **deleted it from the index** | The same admin | One log line. It is not even counted ([pipeline.py](../../src/rag_assistant/ingestion/pipeline.py)) |
| A password, email address or role changes, or an admin ends your logins | The user | The login page, without a reason |
| A refresh token is used twice, so somebody may have copied your login | The user | The login page. The reason is only in the log |
| Somebody becomes an admin | The other admins | A row in the audit log. Nobody is told to look |
| The chat server stops | You | Nothing. Production has no Prometheus and no alerts |
| One of the 6 Prometheus rules fires on your PC | You | A page at `localhost:9090/alerts` |

## 3. Scope

**For whom:** a **user** (chat), an **admin** (documents and accounts), and the **operator** (you: servers and
deploys).

**It works when:**

1. An admin can start an ingest, close the page, and still learn how it ended.
2. Every change to an account reaches its owner, also when somebody else made it.
3. "Why did I get no email?" has an answer in the portal, in a minute, without reading logs.
4. Nobody gets an email that they can't act on.

**Not in scope**

| Left out | Why | Add it when |
|---|---|---|
| SMS, Zalo | They need a phone number, which the app leaves out on purpose ([admin plan, section 1](admin-portal-implementation-plan.md#1-goal-and-scope)) | A feature needs phone numbers |
| Push to a phone or a closed browser | A service worker, and one more outside service per browser. Email covers the need | Users ask for it |
| Webhooks that users type in | The server would call any address a user gives it, also internal ones (SSRF) | Somebody needs it, with OWASP's checks |
| News and marketing | Other rules apply: consent, unsubscribe links | Never by default |
| One-time codes by email | A change to the login, so a decision of its own. It is the best reason to add email: see [D7](#9-decisions-please-confirm) | After phase 2 |
| Word-by-word updates (streaming) | Asking once a minute is enough for a bell | Answers are streamed. Then the bell can use the same connection |

## 4. What the project already decides

These facts limit every design. They come from the code and the plans.

| # | Fact | Effect on notifications |
|---|---|---|
| L1 | The chat server and the admin server share only PostgreSQL | Notifications live in PostgreSQL. Redis runs only on the chat server, and may drop keys that expire when it is full |
| L2 | The ingest queue is in Redis | A job's result and its notification can't be saved in one transaction |
| L3 | The chat page is in Vietnamese, the portal in English, and an admin uses both | Save the type and its values, not a finished sentence |
| L4 | The portal is closed to the internet, the chat page is open | What concerns other people's accounts stays in the portal |
| L5 | The chat server has 4 GB and the models need about 3. The admin server has 1 GB | No new big service |
| L6 | On the admin server, only a container on the host's network can use the AWS role. On the chat server every container can | This decides where emails can be sent from |
| L7 | An API process has 40 threads and at most 10 database connections | No thread and no connection may wait for a mail server |
| L8 | The access token is in the page's memory and goes in a header. The browser's `EventSource` has no option for headers | Live updates need more work than they seem to |
| L9 | You run the table script by hand, and the chat server is updated before the admin server | Old and new code must work with the same rows |
| L10 | No email address was ever checked: an admin types it | An email can reach a stranger. Put nothing private in it |
| L11 | A new package needs your OK. `boto3` is already there, and it can send email with SES | Phases 1 and 2 need no new package |

## 5. What is worth a notification

**The rule:** only if the person would do something now, or must know that it happened in case it wasn't them.
Everything else stays in the log, the audit log or the Usage page.

| Type | When | Who gets it | Shown in | Email (phase 2) |
|---|---|---|---|---|
| `ingest.done` | A job finished. **A warning when files were skipped or removed** | Who started it | Chat | Off, can be turned on |
| `ingest.failed` | A job ended as `error`, `gave_up` or `not_found` | Who started it. Not for `not_found`: also the other admins | Chat | On, can be turned off |
| `account.password_changed` | By the user, or with a one-time code | The user | Both | Always |
| `account.reset_issued` | An admin issued a reset code. The old password has stopped working | The user | Both, after the next login | Always |
| `account.email_changed` | An admin changed the address | The user | Both | Always, to the **old and the new** address |
| `account.role_changed` | `user` to `admin` or back | The user | Both | Always |
| `account.sessions_ended` | An admin ended one or all logins | The user | Both | Always |
| `account.login_copied` | A refresh token was used twice | The user | Both | Always |
| `account.locked` | 5 wrong passwords, in chat or in the portal | The user | Both | Always, at most one a day per app |
| `account.disabled`, `account.enabled` | An admin did it | The user | Nowhere: a disabled user can't log in | Always |
| `admin.access_changed` | An account became or stopped being an admin, an admin was disabled, or got a reset code | **All active admins, also the one who did it** | Portal | Always |
| `documents.changed` *(Could)* | An ingest changed the index | All users | Chat | Never |

- **Why also the admin who did it:** if their account was stolen, they are the one who must hear of it. And with
  only one admin, nobody else would get the message.
- **On purpose no notification:** one wrong password, a chat that failed (the user sees it), an answer that found
  nothing, a full queue, a job that waits or starts, a logout by the user, usage numbers.

## 6. Functional requirements

**Must** = the phase is not done without it. **Should** = expected, can follow. **Could** = only if it is cheap.

### Create

| ID | The system must… | Level | Phase | Done when |
|---|---|---|---|---|
| FR-01 | Create notifications in one place, in `rag_shared`. A feature gives the type, the receivers and the values | Must | 1 | A type that isn't in the list is refused, and a test covers every type in section 5 |
| FR-02 | Save a notification about an account **in the same transaction** as the change | Must | 1 | A change that is rolled back leaves no notification. One that commits always has it |
| FR-03 | Let protection win: a lock, and the end of a copied login, take effect even when their notification can't be saved | Must | 1 | With the insert made to fail, the account is still locked and the login still ended |
| FR-04 | Save the result of an ingest once per job and result, before the job leaves the queue | Must | 1 | The same job run twice shows once. With the database down, the job still ends and the log has a warning |
| FR-05 | Say what an ingest really did: files, chunks, unchanged, skipped **and removed** | Must | 1 | Deleting a file and ingesting the folder shows "1 removed". The pipeline must start to count it |
| FR-06 | Save only the type and its values (IDs, counts, names), never a sentence, HTML or a link | Must | 1 | The same row reads in Vietnamese in chat and in English in the portal |

### Read

| ID | The system must… | Level | Phase | Done when |
|---|---|---|---|---|
| FR-07 | Show a bell with the number of unread ones on both pages, at most "99+" | Must | 1 | The number is right after a reload, and the same in two tabs within a minute |
| FR-08 | List them, newest first, 20 at a time | Must | 1 | One that arrives while you page through is neither shown twice nor hides another |
| FR-09 | Mark one as read, or all. "All" means up to the newest one **on the screen** | Must | 1 | One that arrived a second before the click stays unread |
| FR-10 | Show a new one without a reload, and ask only while the tab is visible | Must | 1 | It appears within 60 s, and at once when you come back to the tab. A hidden tab sends nothing |
| FR-11 | Lead to the place where you can act: the failed jobs, the user's page, the password form | Must | 1 | Every type has a target, or says that there is nothing to do |
| FR-12 | Show a failure or a security event also as a short message on the screen | Should | 1 | The message goes away by itself, the entry in the list stays |
| FR-13 | Change the title of the chat tab when an answer is ready and the tab is hidden. An answer can take 3 minutes | Could | 1 | Only the title changes: no question or answer in it |

### Who may see what

| ID | The system must… | Level | Phase | Done when |
|---|---|---|---|---|
| FR-14 | Show each person only their own | Must | 1 | Somebody else's ID answers 404, like one that never was |
| FR-15 | Check the role **when they are read**, for types that are only for admins | Must | 1 | A former admin no longer sees them, and they are not in the count |
| FR-16 | Return `admin.*` only from the admin API | Must | 1 | The chat API doesn't return them, even to an admin |

### Email

| ID | The system must… | Level | Phase | Done when |
|---|---|---|---|---|
| FR-17 | Send after the change is saved, in the background. No request waits for it | Must | 2 | With a mail server that never answers, changing a password is as fast as before |
| FR-18 | Try again after a timeout, a 429 or a 5xx: 5 tries over about 4 hours, with growing waits and some randomness. Not after an error that stays, like a refused address | Must | 2 | A test with a fake provider sees the tries and the waits |
| FR-19 | Stop and keep everything when SES pauses the whole account, instead of using up the tries | Must | 2 | After the pause ends, the waiting emails go out |
| FR-20 | Save the address together with the event | Must | 2 | The old address gets the message about an email change |
| FR-21 | Say in a security email what happened, when (with the time zone), from where if known, and **what to do and whom to contact if it wasn't you** | Must | 2 | Every `account.*` and `admin.*` template has all four |
| FR-22 | Never put these in an email: a code, password or token; a question or an answer; a file name; another person's data | Must | 2 | A test renders every template with marked values and finds none of them |
| FR-23 | Link only to `CHAT_ORIGIN` and `ADMIN_ORIGIN`, taken from the settings | Must | 2 | A false `Host` header changes no link |
| FR-24 | Stop sending to an address after a hard bounce or a complaint, until it changes | Must | 2 | The portal shows it on the user's page |
| FR-25 | Send at most one email per person and type in 15 minutes. The next one says how many more there were. Security emails are not held back, except `account.locked`: one a day per app | Must | 2 | 20 failed jobs at once make one email |
| FR-26 | Drop an email that comes too late: 24 hours for documents, 72 hours for security | Should | 2 | After two days without a sender, no old "ingest done" goes out |
| FR-27 | Work with email switched off, which is the default. For development, write emails to a folder instead | Must | 2 | Without AWS, all tests pass and phase 1 works |
| FR-28 | Send plain text and simple HTML. No pictures, no tracking | Must | 2 | The text version alone says everything |

### Settings and support

| ID | The system must… | Level | Phase | Done when |
|---|---|---|---|---|
| FR-29 | Let a user turn email on or off for documents. Show that account security can't be turned off, and why | Should | 2 | Turning email off changes nothing in the bell |
| FR-30 | Save a choice as a choice, so a later change of the default doesn't touch it | Should | 2 | A user who never chose follows the default, one who chose doesn't |
| FR-31 | Show admins what happened to a user's emails: waiting, sent, failed, bounced, or not sent and why (turned off, bad address, too late, merged). Never the text | Should | 2 | Goal 3 of section 3 |
| FR-32 | Let an admin send a test email to their own address | Should | 2 | It names the provider's answer when it fails |
| FR-33 | Warn in the portal when sending itself is broken. That can't be reported by email | Must | 2 | The oldest waiting email is over 1 hour old: a banner shows |

### Operator alerts

| ID | The system must… | Level | Phase | Done when |
|---|---|---|---|---|
| FR-34 | Notice from **outside** the chat server that it is silent for 10 minutes, and send one email. One more when it is back | Must | 3 | Stopping the API container sends one email, starting it again one more. A normal deploy sends none |
| FR-35 | Accept "stopped on purpose until…", because you stop the servers to save money | Should | 3 | A planned stop sends nothing |
| FR-36 | Use Prometheus Alertmanager for the 6 rules that exist, instead of building grouping and muting again | Should | 3 | A stopped worker fires 2 rules and sends 1 message |

## 7. Non-functional requirements

**The assumed size:** up to 200 accounts with 5 admins, 1,000 notifications and 100 emails a day. This and the
limits below are first guesses. Correct them in [D5](#9-decisions-please-confirm), and again after a week of real
data.

| ID | Area | Requirement | How to check it |
|---|---|---|---|
| NFR-01 | Reliability | A committed account change never loses its notification or its email | Kill the process between the commit and the sending: it goes out after the restart |
| NFR-02 | Reliability | Nothing shows twice in the app. An email may come twice only after a crash between sending and saving: SES offers no key against duplicates | Kill the sender at that point, and count |
| NFR-03 | Reliability | Chat, login and ingest work while SES or the sender is down | Stop the sender and run the browser tests |
| NFR-04 | Speed | Creating one adds at most 10 ms (P95) to a request | Measure before and after, with PostgreSQL in Docker |
| NFR-05 | Speed | The unread count takes at most 50 ms (P95), a page of the list 100 ms, with 100,000 rows | A test script with that many rows |
| NFR-06 | Speed | In the app within 60 s. Security emails are handed to SES within 2 minutes (P95) | Compare the saved times |
| NFR-07 | Capacity | 200 open pages make under 4 requests a second. They don't count for the chat limit | Use `Authenticated`, like the job status. Load test |
| NFR-08 | Capacity | The sender needs at most 150 MB of memory and one database connection, and **no transaction is open while it talks to SES** | `docker stats`, and a slow fake provider |
| NFR-09 | Security | A failed login still gives the same answer after the same time, whether the account exists, is locked, or was locked just now | The login tests that exist, plus the fifth wrong password |
| NFR-10 | Security | The chat API's database user can add a notification and set the read time. It can't read `admin.*`, and can't change or delete a row's content | SQL tests, like those for `create-tables.sql` |
| NFR-11 | Security | A hacked chat server can at worst create false notifications with our own texts and links, never its own | Follows from FR-06 and FR-23 |
| NFR-12 | Security | The sender's AWS rights: send email from one address, read the bounces back, nothing else. No stored keys | `ses:SendEmail` with `ses:FromAddress`, read access to one queue, and assertions in `infra/tests/` |
| NFR-13 | Security | Names and paths are data: no line breaks in a subject, everything escaped in HTML | A user named `<b>x</b>` with a line break |
| NFR-14 | Security | Failing logins on purpose sends the victim at most 2 emails a day | 100 failures on one account in each app |
| NFR-15 | Security | An open page in the background doesn't keep a login alive. Today a login ends after 7 days without use | Follows from FR-10. Test with a hidden tab |
| NFR-16 | Privacy | Logs hold IDs, types and results. Never an email address or a text | Search the test logs for a marked address |
| NFR-17 | Privacy | Notifications are deleted after 90 days, sending records after 30. The app does it itself, daily, a few rows at a time | Old rows are gone the next day. In phase 1: part of `local-rag-admin`, by hand |
| NFR-18 | Operation | One `notification_id` leads from the event to every try, the result and the read time | Follow one in the portal and in Loki |
| NFR-19 | Operation | The state is readable in production, which has no Prometheus: waiting, oldest, failed in 24 hours | The portal shows them. Metrics too, with fixed labels (type, result) |
| NFR-20 | Compatibility | Additions only in `/api/v1`: raise both contract versions, export both OpenAPI files | `tests/test_api_contract.py` |
| NFR-21 | Compatibility | An unknown type shows a neutral line and breaks nothing. The new tables work with the previous release | Insert a row with a made-up type, and open both pages |
| NFR-22 | Accessibility | WCAG 2.2 AA: the bell's name includes the count, short messages use `role="status"` and don't take the focus, everything works with the keyboard | Browser tests, and one try with a screen reader |
| NFR-23 | Language | Every type has a text in the language of each page that shows it | One test over all types |
| NFR-24 | Simplicity | No new package and no new data store in phases 1 and 2 | `pyproject.toml`, `tests/test_architecture.py` |
| NFR-25 | Cost | Under $1 a month: 3,000 emails cost about $0.30 | The AWS bill |
| NFR-26 | Testing | All tests run without AWS and without sending an email | CI has no AWS login |

## 8. A direction that fits

Not a design yet. It shows that the requirements can be met with what is there.

```mermaid
flowchart TD
    A["Account change<br/>chat API or admin API"] -->|"same transaction"| N[("PostgreSQL<br/>notifications, emails to send")]
    I["Ingest worker<br/>job ended"] -->|"once per job and result"| N
    N --> B["Bell on both pages<br/>asks once a minute"]
    N --> S["Sender on the admin server<br/>takes the next email"]
    S --> E["Amazon SES"]
    E --> U["Mailbox"]
```

For a backend developer: this is the **transactional outbox**. Saving the change and calling the mail server are two
systems, and no transaction covers both. So the change and "an email is due" are saved together, and a small worker
sends it later. The price is that it may send twice after a crash (NFR-02).

| Question | Fits best here | Not chosen |
|---|---|---|
| Where are they stored? | PostgreSQL: both servers reach it, and it can commit with the change | Redis: only on the chat server, no common transaction (L1) |
| Build or install? | **Build.** Few types, two channels | Novu: for one server its docs ask for 4 vCPU and 8 GB, plus MongoDB, Redis and S3. That is more than the chat server. Apprise sends to many services, but doesn't store who read what |
| How does the page learn of a new one? | **It asks once a minute** | Server-sent events: an open connection per tab, and the login header is a problem (L8). FastAPI has them built in when they are needed |
| How does a bounce come back? | SES puts it in a small SQS queue, and the sender reads it there | A web address that AWS calls: the admin server is closed to the internet (L4) |
| How does the sender learn of a new one? | It looks every few seconds | `LISTEN/NOTIFY`: saves a few seconds, and needs a connection that is always open |

## 9. Decisions (please confirm)

| # | Question | Recommendation | Why | The other way |
|---|---|---|---|---|
| D1 | Build or install? | **Build**, in phases | See section 8 | Novu on a server of its own |
| D2 | Where are emails sent from? | **A small container on the admin server**, on the host's network like `admin-ui` | The internet can't reach it, it may use the AWS role (L6), and it can see that the chat server is silent (FR-34) | A thread on the chat server: nothing new to run, but a hacked chat server could then send email in your name, and a stopped one sends nothing |
| D3 | How fast must the bell be? | **60 seconds** | Nothing in section 5 needs seconds | Server-sent events, later |
| D4 | Which language do emails have? | **Vietnamese** for documents and accounts, **English** for `admin.*` and alerts | The language of the page they belong to. No new setting | A language per user |
| D5 | Is the assumed size right? | 200 accounts, 100 emails a day | There is no real data yet | Tell me your numbers |
| D6 | Whom does a user contact when "it wasn't me"? | One address, as a setting | Every security email must name it | |
| D7 | One-time codes by email, after phase 2? | **Yes, as a plan of its own** | It removes a limit that the [admin plan](admin-portal-implementation-plan.md#please-confirm) had to accept: an admin who issues a reset code could use it. And users could reset a password without an admin | Pass codes on by hand, as today |
| D8 | How long are they kept? | 90 days, and 30 for sending records | Long enough to look into a problem | Forever, like the audit log |

**Not checked:** what Vietnam's Personal Data Protection Law (91/2025/QH15, in force since 2026-01-01) asks of these
emails. The accounts are planned in Singapore already, but ask somebody who knows the law before real users come.

## 10. Order of work

| Phase | Steps | Done when |
|---|---|---|
| **1** | Tables and rights in `create-tables.sql` · `rag_shared` code · events in both APIs and the worker · count removed files · endpoints · bell on both pages · README | All Must rows of phase 1. An admin starts an ingest, closes the page, and finds the result later |
| **2** | Domain with SPF, DKIM and DMARC · SES out of its sandbox · AWS role · queue for bounces · sender · templates · settings · page for deliveries | All Must rows of phase 2. A role change reaches a real mailbox, also in a test where SES fails twice |
| **3** | Sign of life from the chat API · check on the admin server · Alertmanager in the `monitoring` profile | Stopping the chat server sends one email |

- **Start early with SES.** A new account may send only 200 emails a day, one per second, and only to checked
  addresses. AWS says it gives a first answer to a request within 96 hours.
- **Phase 3 can share its sign of life** with the `health_samples` table of the
  [dashboard plan](rag-observability-dashboard.md), which isn't built either. Build it once.

## 11. How this breaks in production

| Failure | Effect | Guard |
|---|---|---|
| New code starts before the new tables exist | Account changes fail, because they share a transaction with the notification | Run `create-tables.sql` first, as the README says. FR-03 keeps locks working |
| An attacker fails logins on purpose | The victim's mailbox fills up, and real warnings drown | FR-25, NFR-14 |
| A wrong address in an account | A stranger reads the email, and bounces hurt the sender's reputation. AWS recommends under 2% bounces and 0.1% complaints, and may pause sending | FR-22, FR-24 |
| SES pauses the account | No emails, also no alerts | FR-19, FR-33 |
| The sender dies without a sound | Emails wait, nobody notices | FR-33: the portal looks at the age, not at the process |
| The sender comes back after two days | A flood of old messages | FR-26 |
| Too many notifications | People stop reading, also the important ones | The rule in section 5. Count how many are read, and remove types that nobody opens |
| The tables grow without end | Slow bell, full disk, and then login stops too | NFR-05, NFR-17 |
| Private documents arrive (auth.md, phase 6 and later) | `ingest.failed` shows all admins the name of a private file | Send those only to the owner. **Must be done before private uploads** |
| The admin server is down | No emails and no check of the chat server | Accepted: chat keeps working, and the emails wait in the database |

## 12. What the sources taught

Read on 2027-01-02. The last column says where it went.

| Source | What I took from it | Used in |
|---|---|---|
| [Slack: How Slack rebuilt notifications](https://slack.engineering/how-slack-rebuilt-notifications/) (2026) | Keep *what* you are told apart from *how*. Before, turning off push also hid things in the app. Save choices explicitly | FR-29, FR-30 |
| [Slack: Tracing notifications](https://slack.engineering/tracing-notifications/) (2023) | Follow every single notification, not a sample: support asks about one. Slack's support needed 30% less time to sort out such tickets | FR-31, NFR-18 |
| [LinkedIn: Air Traffic Controller](https://www.linkedin.com/blog/engineering/messaging-notifications/air-traffic-controller-member-first-notifications-at-linkedin) (2018) | One place decides for all features: drop duplicates and old ones, merge, limit. Complaints fell by half | FR-01, FR-25, FR-26 |
| Netflix: Rapid Event Notification System (2022), read in a [copy](https://noise.getoto.net/2022/02/18/rapid-event-notification-system-at-netflix/) because the original refused | Old events are worth nothing. One broken channel must not block the others. Push and pull together | FR-26, NFR-03 |
| [Novu: preferences](https://docs.novu.co/platform/concepts/preferences), [self-hosting](https://docs.novu.co/community/self-hosting-novu/overview) | "Critical" messages that users can't turn off. What running it yourself costs | FR-29, D1 |
| [GitLab: notification emails](https://docs.gitlab.com/user/profile/notifications/) | Which security emails are always sent: password, email address, tokens | Section 5 |
| [Mastodon: grouped notifications](https://docs.joinmastodon.org/methods/grouped_notifications/) | Put a limit on the unread count, so it stays cheap | FR-07 |
| [Knock: message statuses](https://docs.knock.app/send-notifications/message-statuses) | "Seen", "read" and "archived" are different things. Here one read mark is enough | FR-09 |
| [Apprise](https://github.com/caronc/apprise) | A library that sends to many services. It could be a channel later | D1 |
| [Transactional outbox](https://microservices.io/patterns/data/transactional-outbox.html), also at [AWS](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html) | Save the message with the change. It may be sent twice | FR-02, NFR-01, NFR-02 |
| [AWS: Timeouts, retries and backoff with jitter](https://builder.aws.com/content/3EumjoZascWd1oZiEgL8ORlv3qE/timeouts-retries-and-backoff-with-jitter) | Limit the tries, spread them out, repeat in one layer only, not after the caller's own mistakes | FR-18 |
| Amazon SES: [sandbox](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html), [bounces](https://docs.aws.amazon.com/ses/latest/dg/faqs-enforcement.html), [SendEmail](https://docs.aws.amazon.com/ses/latest/APIReference-V2/API_SendEmail.html), [IAM](https://docs.aws.amazon.com/ses/latest/dg/control-user-access.html), [prices](https://aws.amazon.com/ses/pricing/) | The limits and prices in this file. Singapore can send | FR-19, FR-24, NFR-02, NFR-12, NFR-25 |
| [NIST SP 800-63B-4, section 4.6](https://pages.nist.gov/800-63-4/sp800-63b/events/) | An account recovery must be reported to the owner, with what to do if it wasn't them | FR-21 |
| OWASP: [Forgot password](https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html), [Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html), [SSRF](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html) | No password in an email, no links built from the `Host` header, tell the old address too, don't let anybody flood a mailbox, beware of webhooks from users | FR-20, FR-22, FR-23, NFR-14, section 3 |
| [Google: sender guidelines](https://support.google.com/mail/answer/81126) | Every sender needs SPF or DKIM, and under 0.3% spam reports | Section 10 |
| [Google SRE: monitoring](https://sre.google/sre-book/monitoring-distributed-systems/) | Wake somebody only for what is urgent and can be acted on | Section 5 |
| Prometheus: [Alertmanager](https://prometheus.io/docs/alerting/latest/alertmanager/) | It already groups, mutes, and lets one alert hide another | FR-36 |
| MDN: [server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events), [EventSource](https://developer.mozilla.org/en-US/docs/Web/API/EventSource/EventSource), and [FastAPI](https://fastapi.tiangolo.com/tutorial/server-sent-events/) | Six connections per browser without HTTP/2, and no option for a login header | D3, L8 |
| [PostgreSQL: NOTIFY](https://www.postgresql.org/docs/17/sql-notify.html) | Only sent after the commit, with under 8,000 bytes: a signal, not a store | Section 8 |
| WCAG 2.2: [status messages](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html), [timing](https://www.w3.org/WAI/WCAG22/Understanding/timing-adjustable.html) | A message may disappear if it can be read somewhere else | FR-12, NFR-22 |
