"""Private chat: the /start menu, the commands, and the screens behind their buttons."""
from datetime import datetime, timedelta

from telegram.error import TelegramError

from bot.core import (ADMIN_COMMANDS, DENIED, EXPIRED, FMT, INPUTS, MEMBER, NOT_ADMIN, PAGE, RECENT_DAYS, TZ, USER_COMMANDS,
                      action, admin_chats, ask, days_ago, describe, edited, effective, esc, full_name, group_members, guard,
                      in_private, kb, missed_note, notify, now, part_key, post_task, pretty, progress, refresh_post, remind,
                      render, run, settle, show, task_lines, text_input, user_tasks)
from db import database as db

HELP = ("❓ <b>How it works</b>\n"
        "Group admins create tasks and assign them to people and teams of their group. Each person or team completes "
        "the task separately; a team is done as soon as any of its members completes it. Tasks are posted in the group "
        "and sent to you privately, with a ✅ button to complete them.\n\n<b>Everyone</b>\n"
        + "\n".join(f"/{k} – {v}" for k, v in USER_COMMANDS.items())
        + "\n\n<b>Group admins</b>\n" + "\n".join(f"/{k} – {v}" for k, v in ADMIN_COMMANDS.items())
        + "\n/cancel – Stop the current step\n\nYou can also do everything from the /start menu.")
CANT_EDIT = ("This task can't be edited (it's closed, or you aren't an admin of its group).", True)


def task_buttons(tasks, act, prefix=""):
    return [[(f"{prefix}#{t['id']} {t['title'][:40]}", f"{act}:{t['id']}")] for t in tasks]


# ---------- everyone ----------

@action("home")
async def home(update, context):
    u = update.effective_user
    admin = bool(await admin_chats(context, u.id))
    await show(update, context, f"👋 Hi {esc(u.first_name)}! I keep track of the tasks of your Telegram groups.", kb(
        [("📋 My tasks", "my"), ("👥 My groups", "groups")],
        [("🛠 Manage a group", "manage")] if admin else [],
        [("❓ Help", "help")]))


@action("help")
async def help_screen(update, context):
    await show(update, context, HELP, kb([("◀ Menu", "home")]))


@action("my")
async def my_tasks(update, context):
    open_, recent = user_tasks(update.effective_user.id)
    await show(update, context, f"📋 <b>Your open tasks ({len(open_)})</b>\n" + (task_lines(open_) or "Nothing to do 🎉"), kb(
        *task_buttons(open_, "t"),
        [(f"✅ Finished in the last {RECENT_DAYS} days ({len(recent)})", "recent")],
        [("◀ Menu", "home")]))


@action("recent")
async def recent_tasks(update, context):
    recent = user_tasks(update.effective_user.id)[1]
    await show(update, context, f"✅ <b>Finished in the last {RECENT_DAYS} days</b>\n" + (task_lines(recent) or "Nothing yet."),
               kb(*task_buttons(recent, "t"), [("◀ My tasks", "my")]))


@action("t")
async def task_detail(update, context, task_id):
    t = db.task(int(task_id))
    uid = update.effective_user.id
    if not t or not db.involved(t["id"], uid):
        return "This task isn't assigned to you."
    pending = t["status"] == "open" and db.involved(t["id"], uid, pending=True)
    await show(update, context, render(t), kb([("✅ Done", f"d:{t['id']}")] if pending else [], [("◀ My tasks", "my")]))


@action("dl")
async def done_list(update, context):
    open_ = user_tasks(update.effective_user.id)[0]
    await show(update, context, "Which task did you finish?" if open_ else "You have no open tasks 🎉", kb(*task_buttons(open_, "d", "✅ ")))


@action("d")
async def done(update, context, task_id):
    """✅: completes every pending part of the task that is the user's own or their team's."""
    t = db.task(int(task_id))
    if not t or t["status"] != "open":
        return "This task is no longer open."
    if not db.complete_parts(t["id"], update.effective_user.id, now()):
        return ("This task isn't assigned to you, or you already completed it.", True)
    await settle(context.bot, t["id"])
    if not update.callback_query or in_private(update):
        await show(update, context, render(db.task(t["id"])), kb([("◀ My tasks", "my")]))
    return "✅ Done, thanks!"


@action("groups")
async def my_groups(update, context):
    uid = update.effective_user.id
    lines = []
    for c in db.chats():
        try:
            m = await context.bot.get_chat_member(c["chat_id"], uid)
        except TelegramError:
            continue
        if m.status in MEMBER or getattr(m, "is_member", False):
            teams = db.user_teams(c["chat_id"], uid)
            lines.append(f"• <b>{esc(c['title'])}</b>" + (f" — teams: {esc(', '.join(teams))}" if teams else ""))
    await show(update, context, "👥 <b>Your groups</b>\n" + ("\n".join(lines) or "You aren't in any group that uses me yet."),
               kb([("◀ Menu", "home")]))


# ---------- group admins: groups and tasks ----------

@action("manage")
async def manage(update, context):
    chats = await admin_chats(context, update.effective_user.id)
    await show(update, context, "🛠 Which group?" if chats else NOT_ADMIN,
               kb(*[[(c["title"], f"g:{c['chat_id']}")] for c in chats], [("◀ Menu", "home")]))


@action("g")
async def group_menu(update, context, chat):
    if not await guard(update, context, chat):
        return DENIED
    await show(update, context, f"🛠 <b>{esc(db.chat(int(chat))['title'])}</b>", kb(
        [("➕ New task", f"nt:{chat}"), ("📋 Tasks", f"gt:{chat}")],
        [("👥 Teams", f"tm:{chat}"), ("⏰ Reminders", f"ar:{chat}")],
        [("◀ Groups", "manage")]))


@action("gt")
async def group_tasks(update, context, chat):
    if not await guard(update, context, chat):
        return DENIED
    chat_id = int(chat)
    open_, closed = db.open_tasks(chat_id), db.closed_tasks(chat_id, days_ago())
    text = (f"📋 <b>Open tasks — {esc(db.chat(chat_id)['title'])}</b>\n"
            + ("\n".join(f"• <b>#{t['id']} {esc(t['title'])}</b> · {pretty(t['due'])} · {progress(t)}" for t in open_) or "None.")
            + (f"\n\n<b>Closed in the last {RECENT_DAYS} days</b>\n" + task_lines(closed, group=False) if closed else ""))
    await show(update, context, text, kb(*task_buttons(open_ + closed, "at"), [("➕ New task", f"nt:{chat}")], [("◀ Back", f"g:{chat}")]))


async def admin_task_of(update, context, task_id):
    """The task, if the user is an admin of its group."""
    t = db.task(int(task_id))
    if t and await guard(update, context, t["chat_id"]):
        return t


@action("at")
async def admin_task(update, context, task_id, note=""):
    if not (t := await admin_task_of(update, context, task_id)):
        return DENIED
    i, is_open = t["id"], t["status"] == "open"
    offsets, mode, own = effective(t)
    await show(update, context, note + render(t) + f"\n⏰ Reminders: {describe(offsets, mode)}" + ("" if own else " (group default)"), kb(
        [("⏰ Remind now", f"rm:{i}"), ("✏️ Edit", f"ef:{i}")] if is_open else [],
        [("✔️ Mark done for…", f"md:{i}"), ("❌ Cancel task", f"cx:{i}")] if is_open else [],
        [("◀ Tasks", f"gt:{t['chat_id']}")]))


@action("pt")
async def pick_task(update, context, act, chat):
    """Choose one of a group's open tasks, then run action `act` on it."""
    if not await guard(update, context, chat):
        return DENIED
    tasks = db.open_tasks(int(chat))
    await show(update, context, "Which task?" if tasks else "This group has no open tasks.", kb(*task_buttons(tasks, act)))


@action("md")
async def mark_menu(update, context, task_id):
    if not (t := await admin_task_of(update, context, task_id)):
        return DENIED
    parts = [a for a in db.assignees(t["id"]) if not a["done_at"] and not a["left_at"]]
    await show(update, context, render(t) + "\n\n<b>Mark it done for whom?</b>", kb(
        *[[(f"👥 {a['team']}" if a["team_id"] else a["name"] or str(a["user_id"]), f"mk:{a['id']}")] for a in parts],
        [("◀ Back", f"at:{t['id']}")]))


@action("mk")
async def mark_done(update, context, part_id):
    a = db.part(int(part_id))
    if not a or not (t := await admin_task_of(update, context, a["task_id"])):
        return DENIED
    db.complete_part(a["id"], update.effective_user.id, now())
    await settle(context.bot, t["id"])
    await admin_task(update, context, str(t["id"]))
    return "Marked as done."


@action("cx")
async def cancel_confirm(update, context, task_id):
    if not (t := await admin_task_of(update, context, task_id)):
        return DENIED
    if t["status"] != "open":
        return "This task is already closed."
    await show(update, context, render(t) + "\n\n<b>Cancel this task?</b>",
               kb([("❌ Yes, cancel it", f"cy:{t['id']}"), ("◀ No", f"at:{t['id']}")]))


@action("cy")
async def cancel_task(update, context, task_id):
    if not (t := await admin_task_of(update, context, task_id)):
        return DENIED
    if t["status"] == "open":
        db.set_task(t["id"], status="cancelled", closed_at=now())
        await refresh_post(context.bot, t["id"])
    await admin_task(update, context, task_id)
    return "Task cancelled."


# ---------- reminders sent now ----------

def where_buttons(prefix):
    return [("🔒 Privately", f"{prefix}:dm"), ("💬 In the group", f"{prefix}:group")]


@action("rp")
async def remind_pick(update, context, chat):
    """/remind without a task number: one task or all of them."""
    if not await guard(update, context, chat):
        return DENIED
    tasks = db.open_tasks(int(chat))
    await show(update, context, "Remind about which task?" if tasks else "This group has no open tasks.",
               kb([("📣 All open tasks", f"ra:{chat}")] if tasks else [], *task_buttons(tasks, "rm")))


@action("rm")
async def remind_menu(update, context, task_id):
    if not (t := await admin_task_of(update, context, task_id)):
        return DENIED
    await show(update, context, render(t) + "\n\n<b>Remind those who haven't completed it:</b>",
               kb(where_buttons(f"rs:{t['id']}"), [("◀ Back", f"at:{t['id']}")]))


@action("rs")
async def remind_send(update, context, task_id, mode):
    if not (t := await admin_task_of(update, context, task_id)):
        return DENIED
    if t["status"] != "open":
        return "This task is no longer open."
    missed = await remind(context.bot, t, mode)
    await show(update, context, f"⏰ Reminder for <b>#{t['id']} {esc(t['title'])}</b> sent." + missed_note(missed),
               kb([("◀ Back", f"at:{t['id']}")]))


@action("ra")
async def remind_all_menu(update, context, chat):
    if not await guard(update, context, chat):
        return DENIED
    await show(update, context, "<b>Remind everyone with an open task in this group:</b>", kb(where_buttons(f"ras:{chat}")))


@action("ras")
async def remind_all(update, context, chat, mode):
    if not await guard(update, context, chat):
        return DENIED
    missed = []
    for t in db.open_tasks(int(chat)):
        missed += await remind(context.bot, t, mode)
    await show(update, context, "⏰ Reminders sent." + missed_note(missed))


# ---------- creating and editing tasks ----------

def parse_due(text):
    try:
        return datetime.strptime(text.strip(), FMT).strftime(FMT)
    except ValueError:
        return None


async def ask_due(update, context, kind, *args):
    example = (datetime.now(TZ) + timedelta(days=1)).strftime("%Y-%m-%d 18:00")
    await ask(update, context, kind, f"📅 When is it due? Send it as <code>YYYY-MM-DD HH:MM</code> ({TZ.key} time), "
                                     f"e.g. <code>{example}</code>.", *args)


@action("nt")
async def new_task(update, context, chat):
    if not await guard(update, context, chat):
        return DENIED
    context.user_data["draft"] = {"chat": int(chat)}
    await ask(update, context, "title", f"➕ <b>New task in {esc(db.chat(int(chat))['title'])}</b>\n\nSend the task's title.")


@text_input("title")
async def got_title(update, context, text):
    context.user_data["draft"]["title"] = text[:200]
    await ask(update, context, "desc", "Send a description, or skip it.", markup=kb([("Skip ▶", "skip")]))


@text_input("desc")
async def got_description(update, context, text):
    context.user_data["draft"]["description"] = text
    await ask_due(update, context, "due")


@action("skip")
async def skip_description(update, context):
    if "draft" not in context.user_data:
        return EXPIRED
    context.user_data["draft"]["description"] = None
    await ask_due(update, context, "due")


@text_input("due")
async def got_due(update, context, text):
    if not (due := parse_due(text)):
        return await update.message.reply_text("That's not a valid date. Use YYYY-MM-DD HH:MM, e.g. 2026-12-30 18:00.")
    context.user_data.pop("await")
    draft = context.user_data["draft"]
    draft["due"] = due
    await start_picker(update, context, draft["chat"], set(), "new")


async def start_picker(update, context, chat_id, selected, mode, task_id=None):
    """Checklist of the group's teams and members to choose assignees (for a new task, or to edit a task's)."""
    members = await group_members(context, chat_id)
    choices = [(f"👥 {t['name']}", f"t{t['id']}") for t in db.teams(chat_id)] + [(f"👤 {full_name(u)}", f"u{u.id}") for u in members]
    context.user_data["pick"] = {"chat": chat_id, "sel": selected, "mode": mode, "task": task_id, "choices": choices,
                                 "page": 0, "no_members": not members}
    await show_picker(update, context)


async def show_picker(update, context):
    p = context.user_data["pick"]
    page = p["page"]
    rows = [[(("☑️ " if key in p["sel"] else "⬜ ") + label, f"as:{key}")] for label, key in p["choices"][page * PAGE:(page + 1) * PAGE]]
    nav = [(arrow, f"ap:{n}") for arrow, n in (("◀", page - 1), ("▶", page + 1)) if 0 <= n * PAGE < len(p["choices"])]
    note = "\n\n⚠️ I couldn't load the group's members: make me an admin of the group." if p["no_members"] else ""
    await show(update, context, "👥 <b>Who is it for?</b>\nTap people and teams to select them. Each one completes the task "
                                "separately; a team is done when any of its members completes it." + note,
               kb(*rows, nav, [("☑️ Select all members", "aa")], [(f"✅ Done ({len(p['sel'])} selected)", "ad")]))


@action("as")
async def pick_toggle(update, context, key):
    if not (p := context.user_data.get("pick")):
        return EXPIRED
    p["sel"] ^= {key}
    await show_picker(update, context)


@action("ap")
async def pick_page(update, context, page):
    if not (p := context.user_data.get("pick")):
        return EXPIRED
    p["page"] = int(page)
    await show_picker(update, context)


@action("aa")
async def pick_all(update, context):
    if not (p := context.user_data.get("pick")):
        return EXPIRED
    members = {key for _, key in p["choices"] if key[0] == "u"}
    p["sel"] = p["sel"] - members if members <= p["sel"] else p["sel"] | members
    await show_picker(update, context)


@action("ad")
async def pick_done(update, context):
    if not (p := context.user_data.get("pick")):
        return EXPIRED
    if not p["sel"]:
        return ("Select at least one person or team.", True)
    if not await guard(update, context, p["chat"]):
        return DENIED
    context.user_data.pop("pick")
    if p["mode"] == "new":
        await create_task(update, context, p)
    else:
        await save_assignees(update, context, p)


async def create_task(update, context, p):
    draft = context.user_data.pop("draft")
    task_id = db.add_task(p["chat"], draft["title"], draft["description"], draft["due"], update.effective_user.id)
    for key in p["sel"]:
        db.add_part(task_id, key)
    t = db.task(task_id)
    await post_task(context.bot, t)
    missed = await notify(context.bot, t, "📌 New task:", db.recipients(task_id))
    await show(update, context, f"✅ Task <b>#{task_id} {esc(t['title'])}</b> created and posted in {esc(t['chat'])}." + missed_note(missed)
               + f"\n\n⏰ Reminders: group default ({describe(*effective(t)[:2])}).",
               kb([("👍 Use default", "close"), ("⚙️ Customize", f"re:t:{task_id}")]))


@action("close")
async def close_menu(update, context):
    await update.callback_query.edit_message_reply_markup(None)


async def editable(update, context, task_id):
    """The task, if it's open and the user is an admin of its group."""
    t = await admin_task_of(update, context, task_id)
    if t and t["status"] == "open":
        return t


@action("ef")
async def edit_menu(update, context, task_id):
    if not (t := await editable(update, context, task_id)):
        return CANT_EDIT
    i = t["id"]
    await show(update, context, render(t) + "\n\n<b>What do you want to change?</b>", kb(
        [("Title", f"et:{i}"), ("Description", f"ed:{i}"), ("Due date", f"eu:{i}")],
        [("Assignees", f"ea:{i}"), ("Reminders", f"re:t:{i}")],
        [("◀ Back", f"at:{i}")]))


async def apply_edit(update, context, task_id, change, **fields):
    context.user_data.pop("await", None)
    if not await editable(update, context, task_id):
        return await show(update, context, CANT_EDIT[0])
    db.set_task(task_id, **fields)
    if "due" in fields:
        db.clear_reminders(task_id)  # its automatic reminders start over
    missed = await edited(context.bot, task_id, change)
    await admin_task(update, context, str(task_id), note=f"✏️ Updated the {change}." + missed_note(missed) + "\n\n")


@action("et")
async def edit_title(update, context, task_id):
    if not (t := await editable(update, context, task_id)):
        return CANT_EDIT
    await ask(update, context, "etitle", f"Send the new title of <b>#{t['id']} {esc(t['title'])}</b>.", t["id"])


@text_input("etitle")
async def got_new_title(update, context, text, task_id):
    await apply_edit(update, context, task_id, "title", title=text[:200])


@action("ed")
async def edit_description(update, context, task_id):
    if not (t := await editable(update, context, task_id)):
        return CANT_EDIT
    await ask(update, context, "edesc", f"Send the new description of <b>#{t['id']} {esc(t['title'])}</b>.", t["id"],
              markup=kb([("🗑 Remove the description", f"edx:{t['id']}")]))


@text_input("edesc")
async def got_new_description(update, context, text, task_id):
    await apply_edit(update, context, task_id, "description", description=text)


@action("edx")
async def remove_description(update, context, task_id):
    await apply_edit(update, context, int(task_id), "description", description=None)


@action("eu")
async def edit_due(update, context, task_id):
    if not (t := await editable(update, context, task_id)):
        return CANT_EDIT
    await ask_due(update, context, "edue", t["id"])


@text_input("edue")
async def got_new_due(update, context, text, task_id):
    if not (due := parse_due(text)):
        return await update.message.reply_text("That's not a valid date. Use YYYY-MM-DD HH:MM, e.g. 2026-12-30 18:00.")
    await apply_edit(update, context, task_id, "due date", due=due)


@action("ea")
async def edit_assignees(update, context, task_id):
    if not (t := await editable(update, context, task_id)):
        return CANT_EDIT
    current = {part_key(a) for a in db.assignees(t["id"]) if not a["left_at"]}
    await start_picker(update, context, t["chat_id"], current, "edit", t["id"])


async def save_assignees(update, context, p):
    if not await editable(update, context, p["task"]):
        return await show(update, context, CANT_EDIT[0])
    parts = {part_key(a): a["id"] for a in db.assignees(p["task"]) if not a["left_at"]}
    for key in parts.keys() - p["sel"]:
        db.remove_part(parts[key])
    new = [db.add_part(p["task"], key) for key in p["sel"] - parts.keys()]
    await settle(context.bot, p["task"])  # removing the last pending part completes the task
    missed = await edited(context.bot, p["task"], "assignees", new)
    await admin_task(update, context, str(p["task"]), note="✏️ Updated the assignees." + missed_note(missed) + "\n\n")


# ---------- teams ----------

@action("tm")
async def teams_screen(update, context, chat):
    if not await guard(update, context, chat):
        return DENIED
    teams = db.teams(int(chat))
    lines = [f"• <b>{esc(t['name'])}</b> — {len(db.team_members(t['id']))} member(s)" for t in teams]
    await show(update, context, f"👥 <b>Teams — {esc(db.chat(int(chat))['title'])}</b>\n" + ("\n".join(lines) or "No teams yet."),
               kb(*[[(f"👥 {t['name']}", f"te:{t['id']}")] for t in teams], [("➕ New team", f"tn:{chat}")], [("◀ Back", f"g:{chat}")]))


async def team_of(update, context, team_id):
    """The team, if the user is an admin of its group."""
    t = db.team(int(team_id))
    if t and await guard(update, context, t["chat_id"]):
        return t


@action("te")
async def team_screen(update, context, team_id):
    if not (t := await team_of(update, context, team_id)):
        return DENIED
    members = db.team_members(t["id"])
    await show(update, context, f"👥 <b>{esc(t['name'])}</b>\n" + ("\n".join(f"• {esc(m['name'])}" for m in members) or "No members yet."),
               kb([("✏️ Members", f"tk:{t['id']}"), ("🗑 Delete team", f"td:{t['id']}")], [("◀ Teams", f"tm:{t['chat_id']}")]))


@action("pk")
async def pick_team(update, context, act, chat):
    """Choose one of a group's teams, then run action `act` on it."""
    if not await guard(update, context, chat):
        return DENIED
    teams = db.teams(int(chat))
    await show(update, context, "Which team?" if teams else "This group has no teams yet: create one with /newteam.",
               kb(*[[(f"👥 {t['name']}", f"{act}:{t['id']}")] for t in teams]))


@action("tn")
async def new_team(update, context, chat):
    if not await guard(update, context, chat):
        return DENIED
    await ask(update, context, "team", "Send the new team's name: one word, e.g. <code>design</code>.", int(chat))


@text_input("team")
async def got_team(update, context, text, chat_id):
    if " " in text or len(text) > 32:
        return await update.message.reply_text("Team names must be a single word of up to 32 characters. Try again.")
    if not await guard(update, context, chat_id):
        context.user_data.pop("await")
        return await update.message.reply_text(DENIED[0])
    if not (team_id := db.add_team(chat_id, text)):
        return await update.message.reply_text("This group already has a team with that name. Send another name.")
    context.user_data.pop("await")
    await team_members(update, context, str(team_id), note="✅ Team created. Now tick its members.\n\n")


async def show_members(update, context, t, page, note=""):
    members = context.user_data["tk"][1]
    inside = {m["user_id"] for m in db.team_members(t["id"])}
    rows = [[(("☑️ " if uid in inside else "⬜ ") + name, f"tx:{t['id']}:{uid}:{page}")] for uid, name in members[page * PAGE:(page + 1) * PAGE]]
    nav = [(arrow, f"tq:{t['id']}:{n}") for arrow, n in (("◀", page - 1), ("▶", page + 1)) if 0 <= n * PAGE < len(members)]
    note += "" if members else "⚠️ I couldn't load the group's members: make me an admin of the group.\n\n"
    await show(update, context, note + f"👥 <b>{esc(t['name'])}</b>: tap people to add or remove them.", kb(*rows, nav, [("✅ Done", f"te:{t['id']}")]))


@action("tk")
async def team_members(update, context, team_id, note=""):
    if not (t := await team_of(update, context, team_id)):
        return DENIED
    context.user_data["tk"] = (t["id"], [(u.id, full_name(u)) for u in await group_members(context, t["chat_id"])])
    await show_members(update, context, t, 0, note)


@action("tq")
async def team_members_page(update, context, team_id, page):
    if not (t := await team_of(update, context, team_id)) or context.user_data.get("tk", (None,))[0] != t["id"]:
        return EXPIRED
    await show_members(update, context, t, int(page))


@action("tx")
async def team_toggle(update, context, team_id, user_id, page):
    if not (t := await team_of(update, context, team_id)) or context.user_data.get("tk", (None,))[0] != t["id"]:
        return EXPIRED
    uid = int(user_id)
    db.set_member(t["id"], uid, uid not in {m["user_id"] for m in db.team_members(t["id"])})
    await show_members(update, context, t, int(page))


@action("td")
async def delete_team_confirm(update, context, team_id):
    if not (t := await team_of(update, context, team_id)):
        return DENIED
    if busy := db.team_open_tasks(t["id"]):
        return (f"{t['name']} has open tasks ({', '.join(f'#{i}' for i in busy)}). Edit or cancel them first.", True)
    await show(update, context, f"Delete the team <b>{esc(t['name'])}</b>?",
               kb([("🗑 Yes, delete it", f"tdy:{t['id']}"), ("◀ No", f"te:{t['id']}")]))


@action("tdy")
async def delete_team(update, context, team_id):
    if not (t := await team_of(update, context, team_id)):
        return DENIED
    if db.team_open_tasks(t["id"]):
        return ("This team has open tasks. Edit or cancel them first.", True)
    db.delete_team(t["id"])
    await teams_screen(update, context, str(t["chat_id"]))
    return "Team deleted."


# ---------- commands ----------

async def with_group(update, context, name, *pre, chat=None):
    """Run a per-group action in the given group, the user's only admin group, or the one they pick."""
    if chat:
        return await run(update, context, name, *pre, chat)
    chats = await admin_chats(context, update.effective_user.id)
    if len(chats) == 1:
        return await run(update, context, name, *pre, str(chats[0]["chat_id"]))
    await show(update, context, "Choose a group:" if chats else NOT_ADMIN,
               kb(*[[(c["title"], ":".join([name, *pre, str(c["chat_id"])]))] for c in chats]))


def command(kind, name, *pre, pick="pt"):
    """A command: 'user' opens a screen, 'group' needs a group, 'task' takes an optional task number (else one is picked)."""
    async def handler(update, context, chat=None):
        if kind == "user":
            return await run(update, context, name)
        if kind == "group":
            return await with_group(update, context, name, *pre, chat=chat)
        number = (context.args or [""])[0].lstrip("#")
        if number.isdigit():
            return await run(update, context, name, number)
        await with_group(update, context, *(("pt", name) if pick == "pt" else (pick,)), chat=chat)
    return handler


async def done_command(update, context, chat=None):
    number = (context.args or [""])[0].lstrip("#")
    await run(update, context, *(("d", number) if number.isdigit() else ("dl",)))


COMMANDS = {
    "mytasks": command("user", "my"), "mygroups": command("user", "groups"), "help": command("user", "help"), "done": done_command,
    "newtask": command("group", "nt"), "tasks": command("group", "gt"), "edittask": command("task", "ef"),
    "canceltask": command("task", "cx"), "remind": command("task", "rm", pick="rp"), "autoremind": command("group", "ar"),
    "teams": command("group", "tm"), "newteam": command("group", "tn"), "deleteteam": command("group", "pk", "td"),
    "team_add": command("group", "pk", "tk"), "team_remove": command("group", "pk", "tk"),
}


async def start(update, context):
    """/start, or /start <command> from an "open the bot" link."""
    payload = (context.args or [""])[0]
    if payload in COMMANDS:
        context.args = []
        return await COMMANDS[payload](update, context)
    await run(update, context, "home")


async def cancel(update, context):
    stopped = context.user_data.pop("await", None) or context.user_data.get("pick") or context.user_data.get("draft")
    for key in ("pick", "draft"):
        context.user_data.pop(key, None)
    await update.message.reply_text("Stopped." if stopped else "There's nothing to stop.")


async def on_text(update, context):
    """A typed message in private: the answer to the bot's last question, if it asked one."""
    kind, args = context.user_data.get("await") or (None, ())
    if kind:
        return await INPUTS[kind](update, context, update.message.text.strip(), *args)
    await update.message.reply_text("Use /start to open the menu, or /help to see what I can do.")
