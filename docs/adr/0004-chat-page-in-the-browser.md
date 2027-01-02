# ADR 0004: The chat page runs in the browser

Status: accepted, 2027-01-02. Replaces the Streamlit page.

## Problem

- Streamlit ran the page on a server of its own and started the whole script again after every click. Logins, running questions and ingest jobs needed special code for that.
- Its server kept every user's tokens in memory: a restart or a reload of the page ended the login.
- The project had two ways to build a page, with two sets of tools, and two copies of the login code.

## Decisions

| Decision | Why | Not chosen |
|---|---|---|
| A React app, built like the admin portal and next to it in `web/`, with one list of packages | One set of tools, and one copy of the token refresh, which is easy to get wrong | A second project: two copies. Next.js: a server of its own, for pages that need none |
| The login is the one of the portal: the access token in the page's memory, the refresh token in a cookie that scripts can't read, an exact check of the `Origin` header | It is tested, and a stolen script gets a token for 15 minutes at most | Tokens in `localStorage`: any script in the page could take the 30-day login |
| The two cookies have different names | Cookies ignore the port. Locally, a login in chat would otherwise end the one in the portal | |
| Caddy serves the page and the API at one address, and replaces the proxy in front of Streamlit | No CORS, and a first-party cookie | The API on a host name of its own |
| Caddy passes on only `/api/v1`, without `/auth/login` and `/auth/refresh` | Those two put the refresh token in the answer, where a script in the page could read it. Scripts reach them without Caddy | Removing them: they are part of the contract |
| Answers are Markdown without HTML, pictures and links | A text hidden in a document could make the model write a picture whose address carries the chat to another server. The Content Security Policy is the second lock | Allowing links to known sites: answers cite sources by number and need none |
| Refreshes have their own limit per address, 120 per minute | Opening the page is a refresh. With the limit for logins, 10, one office behind one address could open the page only 10 times a minute | Raising the limit for logins: it slows down guessing |

## Consequences

- **Every browser can now reach the chat API**, where before only Streamlit could. So its own checks are the only ones: login, roles, and the limits per user and address. They were already there, and hiding a button was never a check.
- **The tokens now come near the browser.** Before, a script in the page could steal nothing. Now it could use the 15-minute token, so the Content Security Policy allows no script but the page's own.
- The page must be opened at exactly `CHAT_ORIGIN`. At any other address the login answers 403.
- A reload keeps the login but clears the chat from the page. The user opens it again from the list of old conversations (`GET /conversations/{session_id}`, added the same day). For that, Redis keeps 50 turns per chat with their sources. The model still gets only the last `MAX_HISTORY_MESSAGES`, without the sources.
- The image is 93 MB instead of 824 MB, and the web server used 12 MB of memory instead of 65 MB (both idle, measured locally). That matters on a server with 4 GB, of which the models take 3.
- Streamlit stays for one developer tool, `tools/chroma_browser.py`, in the extra `tools`.
