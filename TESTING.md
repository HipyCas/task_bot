# Manual test checklist

Try the bot on real Telegram with a throwaway bot and group. Each step says what should happen; note anything that doesn't.

## Setup

- [ ] Create a test bot with [@BotFather](https://t.me/BotFather) (`/newbot`) and get `API_ID`/`API_HASH` at [my.telegram.org](https://my.telegram.org).
- [ ] Fill `.env` (`TELEGRAM_BOT_TOKEN`, `API_ID`, `API_HASH`, `TZ`), delete any old `tasks.db`, run `python main.py`.
- [ ] You need three Telegram accounts: **A** (group admin), **B** and **C** (members). C never opens a private chat with the bot until step 5.
- [ ] A creates a group with B and C.

## 1. Adding the bot

- [ ] A adds the bot as a plain member → the bot greets the group and asks to be made admin.
- [ ] A makes the bot admin (no rights needed) → no new message.
- [ ] B types `/tasks` in the group → "No open tasks in this group 🎉".
- [ ] B types `/help` in the group → command list.

## 2. Menus and commands

- [ ] A and B open the bot privately and press Start → menu. A sees "🛠 Manage a group", B doesn't.
- [ ] Type `/` in each private chat: A's list includes `/newtask`, `/cancel`, etc.; B's only has `/start`, `/mytasks`, `/done`, `/mygroups`, `/help` (if A's list isn't updated yet, close and reopen the chat).
- [ ] B: `/mygroups` → the group, no teams.
- [ ] B: `/newtask` → "You aren't an admin of any group that uses me."

## 3. Teams

- [ ] A: `/newteam` → asks the name → `design` → member checklist: tick B → ✅ Done → team shows B.
- [ ] A in the group: `/team_add design @C` (C's username) → "Team design: added C".
- [ ] A in the group: reply to one of B's messages with `/team_remove design` → "removed B". Re-add B with `/team_add design @B`.
- [ ] A: `/teams` → design, 2 members.

## 4. Creating a task

- [ ] A: `/newtask` → title `Slides` → Skip description → due date tomorrow → checklist shows `👥 design` and every member.
- [ ] Try "☑️ Select all members" (ticks everyone, tap again to untick), then select **only B** and **design** → ✅ Done.
- [ ] A gets "Task #1 created… ⚠️ Couldn't send a private message to: @C" (C never started the bot), with "Use default" / "Customize".
- [ ] The group shows the post: title, due date, `⏳ @B`, `⏳ 👥 design`, buttons ✅ Done and 📋 My tasks.
- [ ] B receives "📌 New task" privately with ✅.

## 5. Completing

- [ ] C taps "📋 My tasks" on the group post → the bot's private chat opens, C presses Start → C's task list (via design).
- [ ] An account that isn't assigned taps ✅ on the post → popup "isn't assigned to you".
- [ ] C taps ✅ on the post → popup "Done" → post shows `✅ 👥 design by C · <time>`; B still `⏳`.
- [ ] B: `/mytasks` → Slides listed → tap it → details → ✅ Done → post shows `✅ @B`, the task is "✅ completed", buttons gone.
- [ ] B: `/mytasks` → 0 open, "Finished in the last 7 days (1)".

## 6. Admin task management

- [ ] A creates a second task for B and C individually.
- [ ] A: `/tasks` → the task with "0/2 done" → open it: statuses, reminders "off (group default)", buttons.
- [ ] ✏️ Edit → Title → send a new title → group post updates; B and C get "✏️ Changed (title)".
- [ ] ✏️ Edit → Due date → new date → post updates; B and C notified.
- [ ] ✏️ Edit → Assignees → untick C → C's line disappears from the post; only B is notified.
- [ ] ✔️ Mark done for… → B → post shows `✅ @B by A`, task completed.
- [ ] A creates a third task, then `/canceltask` → pick it → confirm → post says "❌ cancelled".
- [ ] `/edittask 3` on that cancelled task → "can't be edited".

## 7. Reminders

- [ ] A: `/remind` → All open tasks or one → Privately → pending assignees get "⏰ Reminder" with ✅; anyone unreachable is listed to A.
- [ ] Same with "In the group" → a reminder replying to the task's post, mentioning only those still pending.
- [ ] A: `/autoremind` → shows "Group default: off" → Change → tick `1d` and `2h`, choose Privately → screen shows "1d 2h before · privately".
- [ ] Create a task due in ~1 hour 10 minutes; on its last step choose ⚙️ Customize → tick `1h` and choose In the group → within ~10 minutes the group gets a reminder (once).
- [ ] `/autoremind` lists that task under "Tasks with their own reminders"; "↩️ Use the group default" on it goes back to the default.
- [ ] Edit that task's due date → its reminders start over.

## 8. People leaving and the bot being removed

- [ ] Assign a task to C individually and to design; C leaves the group → C disappears from design (`/teams`), the post shows `🚪 @C left the group`.
- [ ] A removes the bot from the group → A (and whoever created tasks there) gets "removed me from …"; B's `/mytasks` no longer shows that group's tasks; `/mygroups` doesn't list it.
- [ ] A adds the bot back → tasks are visible again.

## 9. Commands typed in the group

- [ ] B types `/mytasks` in the group → answer arrives in B's private chat, nothing posted in the group.
- [ ] An account that never started the bot types `/mytasks` in the group → reply with an "💬 Open the bot" button.
- [ ] A types `/newtask` in the group → continues privately with this group already chosen.
- [ ] `/cancel` in the middle of `/newtask` → "Stopped."
