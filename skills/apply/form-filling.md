# Filling application forms in the browser

## Before the first form

1. **Load the browser tools in one go**, including `tabs_context_mcp`, `tabs_create_mcp`, `navigate`, `get_page_text`, `find`, `computer`, `form_input`, `file_upload` and `tabs_close_mcp`.
2. **Check whose browser this is.** Call `tabs_context_mcp`, open a new tab, and find the signed-in account. For a Chrome profile signed in to Google, `https://myaccount.google.com/` shows the address. It should match the email in the user's profile. If it shows someone else, such as a work account, or you can't tell, stop and ask the user to connect the right browser profile. Do this once per session, and again if the connected browser changes.
3. **Work only in tabs you created.** Don't type into a tab the user may be using. If you need one of theirs, say what you're about to do first.

## Opening the form

- **Greenhouse:** the form is on the posting page, often below the description. `questions.md` already lists its questions.
- **Lever:** the posting URL plus `/apply`.
- **Ashby:** the posting URL plus `/application`.
- **Workday and other sites with accounts:** the user creates the account and signs in. Then fill. Choose to apply manually rather than autofill from the resume, so every field holds what the packet says. A saved profile prefills old answers: check each prefilled field against the profile.
- **Any other company site:** you may click the one control that opens the application form, such as "Apply for this job", before you register the form.
- **Register the form** as soon as it's open: `jobsearch form <id> --url '<address>'`. From then on, only filling works until the user names the application.
- **From LinkedIn:** read the company's application link and open it in your tab, rather than clicking LinkedIn's Apply button. Never use Easy Apply.
- **Pick the posting by URL, never by title.** Companies post the same title for several countries and cities.

## Filling fields

The submit lock blocks clicks, Enter, Space and page scripts on the form, because any of them could press Submit. Work with the keyboard and `form_input`:

- **Text fields:** use `form_input`, then read the field back. If it reports success and leaves the field empty, press Tab until the field has the focus, check with a screenshot, and type.
- **Dropdowns that search as you type** (most modern forms): reach the field with Tab, type a few letters of the option, then press Tab. Check that the right option was picked, especially when options share text, such as "Male" and "Female", or a "No" that also matches "now" inside a long "Yes" option.
- **Plain selects:** `form_input` with the option's text.
- **City or location autocomplete:** type the city and region, such as "Columbus, Ohio", wait a moment, and press Down then Tab. Never type a street address there.
- **Phone with a country picker:** type the country name, then Tab.
- **What can't be filled this way,** such as a custom dropdown or a date picker that only takes clicks: leave it, and list it for the user in the hand-over.
- **Resume upload:** use `file_upload` on the hidden file input (find it with `find "file input"`), not the visible Attach button.
- **Checkboxes:** `form_input` with true, then zoom in to confirm.
- **Never type over a button.** Take a screenshot to see where the focus is before typing. A space typed on a focused button presses it.
- **Cookie banners** that cover the form: ask the user to decline the optional cookies.
- **Forms with several steps:** "Next" is a click, so it's the user's. Fill the step, tell them it's ready, and carry on when they say they've moved on.

## Checking before the hand-over

Read the form with `get_page_text`, which shows dropdown values, and take zoomed screenshots of the text fields. Compare every field with the packet. Fix what's wrong before showing the user.

## Tabs

Closing the first tab of Claude's tab group dissolves the group: the other tabs fall out and can no longer be driven or closed. Close finished tabs newest first, and the first one last, after the last form is done.

## When to stop

A sign-in or account page: ask the user to sign in or create the account, then continue. Never type a password yourself.

A CAPTCHA, an unexpected dialog, the wrong account, a request for payment, or a field asking for a government ID number, tax or bank details: stop, and tell the user what happened.
