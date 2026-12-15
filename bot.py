import os, re, io, sqlite3, asyncio
from datetime import datetime, timedelta, timezone
from collections import defaultdict, deque

import discord
from discord.ext import commands
from discord import app_commands
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv('BOT_TOKEN', '').strip()
GUILD_ID = int(os.getenv('GUILD_ID', '0') or 0)
OWNER_USER_ID = int(os.getenv('OWNER_USER_ID', '1049298409611346054') or 0)
ADMIN_IDS = {int(x.strip()) for x in os.getenv('ADMIN_IDS', '').split(',') if x.strip().isdigit()}
DB_PATH = os.getenv('DATABASE_PATH', 'nrz_empire.sqlite3')
PREFIX = os.getenv('BOT_PREFIX', '!')

intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.messages = True
intents.message_content = True
bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None)
recent_opens = defaultdict(deque)

# -------------------- Database --------------------
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

with db() as con:
    con.execute('''CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)''')
    con.execute('''CREATE TABLE IF NOT EXISTS tickets (
        channel_id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
        ticket_no INTEGER NOT NULL, ticket_type TEXT NOT NULL, status TEXT NOT NULL,
        claimed_by INTEGER, created_at TEXT NOT NULL, closed_at TEXT)''')
    con.execute('''CREATE TABLE IF NOT EXISTS reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
        rating INTEGER NOT NULL, feedback TEXT NOT NULL, image_url TEXT, created_at TEXT NOT NULL,
        UNIQUE(guild_id, user_id))''')
    con.execute('''CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL)''')

DEFAULTS = {
    'ticket_channel': '', 'review_channel': '', 'log_channel': '', 'category': '',
    'staff_role': '', 'admin_role': '', 'owner_role': '',
    'ticket_panel_title': 'NRZ EMPIRE | SUPPORT CENTER',
    'ticket_panel_text': 'Need help or want to purchase something? Select an option below to create a private ticket. Our team will assist you as soon as possible.',
    'ticket_panel_media': '', 'review_panel_title': 'NRZ EMPIRE | CUSTOMER REVIEWS',
    'review_panel_text': 'Purchased a product or service from NRZ EMPIRE? Share your honest feedback and rate your experience.',
    'review_panel_media': '', 'ticket_category_name': 'NRZ EMPIRE TICKETS',
    'spam_limit': '3', 'spam_window_minutes': '10', 'timeout_minutes': '10'
}

def setting(key):
    with db() as con:
        row = con.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return row['value'] if row else DEFAULTS.get(key, '')

def set_setting(key, value):
    with db() as con:
        con.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, str(value)))

def next_number(name):
    with db() as con:
        con.execute('INSERT INTO counters(name,value) VALUES(?,1) ON CONFLICT(name) DO UPDATE SET value=value+1', (name,))
        return con.execute('SELECT value FROM counters WHERE name=?', (name,)).fetchone()['value']

def is_admin_id(user_id):
    return user_id == OWNER_USER_ID or user_id in ADMIN_IDS

def role_id(key):
    try: return int(setting(key)) if setting(key) else 0
    except ValueError: return 0

def has_role(member, key):
    rid = role_id(key)
    return bool(rid and any(r.id == rid for r in getattr(member, 'roles', [])))

def is_staff(member):
    return member.guild_permissions.administrator or is_admin_id(member.id) or has_role(member, 'owner_role') or has_role(member, 'admin_role') or has_role(member, 'staff_role')

def is_ticket_manager(member):
    return member.guild_permissions.administrator or is_admin_id(member.id) or has_role(member, 'owner_role') or has_role(member, 'admin_role') or has_role(member, 'staff_role')

async def get_text_channel(guild, key):
    try:
        cid = int(setting(key))
        channel = guild.get_channel(cid)
        return channel if isinstance(channel, discord.TextChannel) else None
    except (ValueError, TypeError): return None

async def send_log(guild, message, file=None):
    channel = await get_text_channel(guild, 'log_channel')
    if channel:
        try: await channel.send(message, file=file) if file else await channel.send(message)
        except discord.HTTPException: pass

# -------------------- Ticket UI --------------------
TICKET_TYPES = {
    'buy': ('🛒 Buy a Product', discord.ButtonStyle.success),
    'support': ('🎧 Help & Support', discord.ButtonStyle.primary),
    'report': ('🚨 Report Issues', discord.ButtonStyle.danger),
}

class TicketPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketOpenButton('buy', '🛒 Buy a Product', discord.ButtonStyle.success))
        self.add_item(TicketOpenButton('support', '🎧 Help & Support', discord.ButtonStyle.primary))
        self.add_item(TicketOpenButton('report', '🚨 Report Issues', discord.ButtonStyle.danger))

class TicketOpenButton(discord.ui.Button):
    def __init__(self, kind, label, style):
        super().__init__(label=label, style=style, custom_id=f'nrz:ticket:{kind}')
        self.kind = kind
    async def callback(self, interaction: discord.Interaction):
        await create_ticket(interaction, self.kind)

async def create_ticket(interaction, kind):
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return await interaction.response.send_message('Please use this button inside NRZ EMPIRE.', ephemeral=True)
    guild, member = interaction.guild, interaction.user
    with db() as con:
        existing = con.execute("SELECT channel_id FROM tickets WHERE guild_id=? AND user_id=? AND status='open'", (guild.id, member.id)).fetchone()
    if existing:
        ch = guild.get_channel(existing['channel_id'])
        msg = f'You already have an open ticket: {ch.mention}' if ch else 'You already have an open ticket. Please contact staff.'
        return await interaction.response.send_message(msg, ephemeral=True)

    now = datetime.now(timezone.utc)
    key = f'opens:{guild.id}:{member.id}'
    attempts = recent_opens[key]
    window = max(1, int(setting('spam_window_minutes') or 10))
    while attempts and (now - attempts[0]).total_seconds() > window * 60: attempts.popleft()
    attempts.append(now)
    limit = max(2, int(setting('spam_limit') or 3))
    if len(attempts) >= limit:
        mins = max(1, int(setting('timeout_minutes') or 10))
        try:
            await member.timeout(timedelta(minutes=mins), reason='Repeated ticket creation spam')
            await send_log(guild, f'⏱️ {member.mention} was timed out for {mins} minutes after repeated ticket creation attempts.')
            attempts.clear()
            return await interaction.response.send_message(f'Ticket spam detected. You have been timed out for {mins} minutes.', ephemeral=True)
        except discord.Forbidden:
            return await interaction.response.send_message('Ticket spam detected, but I cannot timeout you. Please stop creating repeated tickets.', ephemeral=True)

    await interaction.response.defer(ephemeral=True, thinking=True)
    category = None
    try:
        cid = int(setting('category')) if setting('category') else 0
        category = guild.get_channel(cid) if cid else None
    except ValueError: pass
    if not isinstance(category, discord.CategoryChannel):
        category = discord.utils.get(guild.categories, name=setting('ticket_category_name'))
        if category is None:
            try: category = await guild.create_category(setting('ticket_category_name'))
            except discord.Forbidden:
                return await interaction.followup.send('I need Manage Channels permission to create the ticket category.', ephemeral=True)

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True, attach_files=True)
    }
    for keyrole in ('owner_role', 'admin_role', 'staff_role'):
        rid = role_id(keyrole); role = guild.get_role(rid) if rid else None
        if role: overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, manage_messages=True)
    number = next_number(f'ticket:{guild.id}')
    safe_name = re.sub(r'[^a-z0-9-]', '', member.name.lower().replace(' ', '-'))[:16] or 'user'
    try:
        channel = await guild.create_text_channel(f'ticket-{number:03d}-{safe_name}', category=category, overwrites=overwrites, topic=f'NRZ ticket #{number} | user_id={member.id} | type={kind}')
    except discord.Forbidden:
        return await interaction.followup.send('I need Manage Channels and Manage Roles permissions to create tickets.', ephemeral=True)
    with db() as con:
        con.execute('INSERT INTO tickets(channel_id,guild_id,user_id,ticket_no,ticket_type,status,created_at) VALUES(?,?,?,?,?,?,?)',
                    (channel.id, guild.id, member.id, number, kind, 'open', now.isoformat()))
    embed = discord.Embed(title=f'🎫 Ticket #{number:03d}', description=f'Welcome {member.mention}!\n\n**Department:** {TICKET_TYPES[kind][0]}\nA team member will be with you shortly. Please describe what you need help with and provide relevant details.', color=discord.Color.blurple(), timestamp=now)
    embed.add_field(name='Ticket owner', value=f'{member.mention}\n`{member.id}`', inline=True)
    embed.add_field(name='Status', value='🟢 Open • Unclaimed', inline=True)
    embed.set_footer(text='NRZ EMPIRE • Support Team')
    await channel.send(content=f'{member.mention} ' + ' '.join(r.mention for r in [guild.get_role(role_id(k)) for k in ('owner_role','admin_role','staff_role')] if r), embed=embed, view=TicketControls())
    await interaction.followup.send(f'Your ticket has been created: {channel.mention}', ephemeral=True)
    await send_log(guild, f'🟢 **Ticket #{number:03d} opened** by {member.mention} • Type: **{kind}** • {channel.mention}')

class TicketControls(discord.ui.View):
    def __init__(self): super().__init__(timeout=None)
    @discord.ui.button(label='Claim Ticket', emoji='🙋', style=discord.ButtonStyle.primary, custom_id='nrz:claim')
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not is_staff(interaction.user):
            return await interaction.response.send_message('Only Owner, Admin or Staff can claim tickets.', ephemeral=True)
        with db() as con:
            row = con.execute("SELECT claimed_by,status,ticket_no FROM tickets WHERE channel_id=?", (interaction.channel_id,)).fetchone()
            if not row or row['status'] != 'open': return await interaction.response.send_message('This ticket is not open.', ephemeral=True)
            if row['claimed_by'] and row['claimed_by'] != interaction.user.id:
                return await interaction.response.send_message(f'This ticket is already claimed by <@{row["claimed_by"]}>.', ephemeral=True)
            con.execute('UPDATE tickets SET claimed_by=? WHERE channel_id=?', (interaction.user.id, interaction.channel_id))
        await interaction.response.send_message(f'🙋 Ticket claimed by {interaction.user.mention}.')
        await send_log(interaction.guild, f'🙋 **Ticket #{row["ticket_no"]:03d} claimed** by {interaction.user.mention} • {interaction.channel.mention}')
    @discord.ui.button(label='Close Ticket', emoji='🔒', style=discord.ButtonStyle.danger, custom_id='nrz:close')
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        with db() as con:
            row = con.execute("SELECT user_id,ticket_no,status FROM tickets WHERE channel_id=?", (interaction.channel_id,)).fetchone()
        if not row or row['status'] != 'open': return await interaction.response.send_message('This ticket is already closed.', ephemeral=True)
        if interaction.user.id != row['user_id'] and not (isinstance(interaction.user, discord.Member) and is_ticket_manager(interaction.user)):
            return await interaction.response.send_message('Only the ticket owner or support staff can close this ticket.', ephemeral=True)
        await interaction.response.send_message('Are you sure you want to close this ticket?', view=CloseConfirm(), ephemeral=True)

class CloseConfirm(discord.ui.View):
    def __init__(self): super().__init__(timeout=60)
    @discord.ui.button(label='Confirm Close', style=discord.ButtonStyle.danger, emoji='🔒')
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        channel = interaction.channel
        with db() as con:
            row = con.execute("SELECT user_id,ticket_no,status FROM tickets WHERE channel_id=?", (channel.id,)).fetchone()
            if not row or row['status'] != 'open': return await interaction.followup.send('Ticket already closed.', ephemeral=True)
            con.execute("UPDATE tickets SET status='closed',closed_at=? WHERE channel_id=?", (datetime.now(timezone.utc).isoformat(), channel.id))
        lines = [f'NRZ EMPIRE - Ticket #{row["ticket_no"]:03d}', f'Closed by: {interaction.user} ({interaction.user.id})', f'Created: {channel.created_at.isoformat()}', '-'*60]
        try:
            async for msg in channel.history(limit=None, oldest_first=True):
                stamp = msg.created_at.strftime('%Y-%m-%d %H:%M:%S UTC')
                body = msg.content or ''
                if msg.embeds: body += ' [embed]'
                if msg.attachments: body += ' [attachments: ' + ', '.join(a.url for a in msg.attachments) + ']'
                lines.append(f'[{stamp}] {msg.author} ({msg.author.id}): {body}')
            data = '\n'.join(lines).encode('utf-8', errors='replace')
            file = discord.File(io.BytesIO(data), filename=f'ticket-{row["ticket_no"]:03d}-transcript.txt')
            await send_log(interaction.guild, f'🔒 **Ticket #{row["ticket_no"]:03d} closed** by {interaction.user.mention}. Transcript attached.', file=file)
        except Exception as e:
            await send_log(interaction.guild, f'⚠️ Ticket #{row["ticket_no"]:03d} closed, but transcript generation failed: `{type(e).__name__}`')
        await interaction.followup.send('Ticket closed. This channel will be deleted in a few seconds.', ephemeral=True)
        try:
            await channel.send(f'🔒 Ticket closed by {interaction.user.mention}.')
            await asyncio.sleep(5)
            await channel.delete(reason=f'Ticket #{row["ticket_no"]} closed')
        except discord.Forbidden: pass

# -------------------- Review UI --------------------
class ReviewPanel(discord.ui.View):
    def __init__(self): super().__init__(timeout=None)
    @discord.ui.button(label='Give a Review', emoji='💚', style=discord.ButtonStyle.success, custom_id='nrz:review:start')
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        with db() as con:
            old = con.execute('SELECT id FROM reviews WHERE guild_id=? AND user_id=?', (interaction.guild_id, interaction.user.id)).fetchone()
        if old: return await interaction.response.send_message('You have already submitted a review. Please contact an admin if you need it corrected.', ephemeral=True)
        await interaction.response.send_message('Choose your rating:', view=RatingView(), ephemeral=True)

class RatingView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)
        for n in range(1,6): self.add_item(RatingButton(n))

class RatingButton(discord.ui.Button):
    def __init__(self, rating):
        super().__init__(label=f'{rating} ★', style=discord.ButtonStyle.secondary, custom_id=f'nrz:review:rating:{rating}')
        self.rating = rating
    async def callback(self, interaction):
        await interaction.response.send_modal(ReviewModal(self.rating))

class ReviewModal(discord.ui.Modal):
    def __init__(self, rating):
        super().__init__(title=f'NRZ EMPIRE Review • {rating}/5')
        self.rating = rating
        self.feedback = discord.ui.TextInput(label='Your feedback', placeholder='Write an honest review...', style=discord.TextStyle.paragraph, min_length=3, max_length=1000)
        self.image = discord.ui.TextInput(label='Screenshot URL (optional)', placeholder='https://...', required=False, max_length=400)
        self.add_item(self.feedback); self.add_item(self.image)
    async def on_submit(self, interaction):
        url = str(self.image.value).strip() or None
        if url and not re.match(r'^https://\S+$', url):
            return await interaction.response.send_message('Screenshot URL must start with https://', ephemeral=True)
        with db() as con:
            try:
                con.execute('INSERT INTO reviews(guild_id,user_id,rating,feedback,image_url,created_at) VALUES(?,?,?,?,?,?)',
                            (interaction.guild_id, interaction.user.id, self.rating, str(self.feedback.value), url, datetime.now(timezone.utc).isoformat()))
            except sqlite3.IntegrityError:
                return await interaction.response.send_message('You have already submitted a review.', ephemeral=True)
        channel = await get_text_channel(interaction.guild, 'review_channel')
        if not channel:
            return await interaction.response.send_message('Your review was saved, but the review channel is not configured. Please notify an admin.', ephemeral=True)
        embed = discord.Embed(title='💚 Customer Review', color=discord.Color.green(), timestamp=datetime.now(timezone.utc))
        embed.add_field(name='Customer', value=f'{interaction.user.mention}\n`{interaction.user.id}`', inline=True)
        embed.add_field(name='Rating', value=f'{"⭐" * self.rating} ({self.rating}/5)', inline=True)
        embed.add_field(name='Feedback', value=str(self.feedback.value), inline=False)
        if url: embed.set_image(url=url)
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        embed.set_footer(text='NRZ EMPIRE • Verified customer feedback')
        await channel.send(embed=embed)
        await interaction.response.send_message('Thank you! Your review has been submitted. 💚', ephemeral=True)
        await send_log(interaction.guild, f'⭐ New {self.rating}/5 review submitted by {interaction.user.mention}.')

# -------------------- Panel publishing --------------------
def make_panel_embed(review=False):
    title = setting('review_panel_title' if review else 'ticket_panel_title')
    desc = setting('review_panel_text' if review else 'ticket_panel_text')
    media = setting('review_panel_media' if review else 'ticket_panel_media')
    embed = discord.Embed(title=title, description=desc, color=discord.Color.green() if review else discord.Color.blurple())
    embed.set_footer(text='NRZ EMPIRE • ' + ('Customer Reviews' if review else 'Support Team'))
    if media:
        if media.lower().endswith(('.gif','.png','.jpg','.jpeg','.webp')): embed.set_image(url=media)
        else: embed.add_field(name='Media', value=f'[Open image / GIF]({media})', inline=False)
    return embed

async def publish_panel(guild, review=False):
    channel = await get_text_channel(guild, 'review_channel' if review else 'ticket_channel')
    if not channel: return False, 'Channel not configured. Set it using `!set review_channel ID` or `!set ticket_channel ID`.'
    await channel.send(embed=make_panel_embed(review), view=ReviewPanel() if review else TicketPanel())
    return True, f'Panel published in {channel.mention}.'

# -------------------- Admin DM management --------------------
HELP_TEXT = '''**NRZ EMPIRE Admin DM Commands**\n`!help` - Show commands\n`!set <key> <value>` - Update a setting\n`!get <key>` - View a setting\n`!panel` - Publish ticket panel\n`!reviewpanel` - Publish review panel\n`!stats` - View ticket/review stats\n`!ticketconfig` - Show configuration keys\n\n**Setting keys:** `ticket_channel`, `review_channel`, `log_channel`, `category`, `staff_role`, `admin_role`, `owner_role`, `ticket_panel_title`, `ticket_panel_text`, `ticket_panel_media`, `review_panel_title`, `review_panel_text`, `review_panel_media`, `ticket_category_name`, `spam_limit`, `spam_window_minutes`, `timeout_minutes`.\nUse numeric Discord IDs for channel/category/role settings. Use `none` to clear an ID setting.'''

@bot.command(name='help')
async def admin_help(ctx):
    if not ctx.guild and is_admin_id(ctx.author.id): await ctx.reply(HELP_TEXT)

@bot.command(name='set')
async def admin_set(ctx, key: str = None, *, value: str = None):
    if ctx.guild or not is_admin_id(ctx.author.id): return
    if not key or value is None: return await ctx.reply('Usage: `!set key value`\n' + HELP_TEXT)
    key = key.lower()
    allowed = set(DEFAULTS)
    if key not in allowed: return await ctx.reply('Unknown setting. Use `!ticketconfig`.')
    value = value.strip()
    if value.lower() == 'none' and key in {'ticket_channel','review_channel','log_channel','category','staff_role','admin_role','owner_role'}: value = ''
    if key in {'ticket_channel','review_channel','log_channel','category','staff_role','admin_role','owner_role','spam_limit','spam_window_minutes','timeout_minutes'} and value:
        if not value.isdigit(): return await ctx.reply('This setting requires a numeric ID/value.')
    set_setting(key, value)
    await ctx.reply(f'✅ Updated `{key}`.')

@bot.command(name='get')
async def admin_get(ctx, key: str = None):
    if ctx.guild or not is_admin_id(ctx.author.id): return
    if not key: return await ctx.reply('Usage: `!get key`')
    if key not in DEFAULTS: return await ctx.reply('Unknown setting.')
    await ctx.reply(f'`{key}` = `{setting(key) or "(not set)"}`')

@bot.command(name='ticketconfig')
async def ticketconfig(ctx):
    if ctx.guild or not is_admin_id(ctx.author.id): return
    await ctx.reply('**Available keys:**\n' + ', '.join(f'`{x}`' for x in DEFAULTS))

@bot.command(name='panel')
async def ticket_panel_command(ctx):
    if ctx.guild or not is_admin_id(ctx.author.id): return
    guild = bot.get_guild(GUILD_ID)
    if not guild: return await ctx.reply('Configured GUILD_ID is not available. Check bot is in that server.')
    ok, msg = await publish_panel(guild, False); await ctx.reply(('✅ ' if ok else '⚠️ ') + msg)

@bot.command(name='reviewpanel')
async def review_panel_command(ctx):
    if ctx.guild or not is_admin_id(ctx.author.id): return
    guild = bot.get_guild(GUILD_ID)
    if not guild: return await ctx.reply('Configured GUILD_ID is not available. Check bot is in that server.')
    ok, msg = await publish_panel(guild, True); await ctx.reply(('✅ ' if ok else '⚠️ ') + msg)

@bot.command(name='stats')
async def admin_stats(ctx):
    if ctx.guild or not is_admin_id(ctx.author.id): return
    with db() as con:
        opened = con.execute("SELECT COUNT(*) n FROM tickets WHERE status='open'").fetchone()['n']
        total = con.execute('SELECT COUNT(*) n FROM tickets').fetchone()['n']
        reviews = con.execute('SELECT COUNT(*) n FROM reviews').fetchone()['n']
        avg = con.execute('SELECT AVG(rating) a FROM reviews').fetchone()['a']
    await ctx.reply(f'**NRZ EMPIRE Statistics**\n🎫 Total tickets: `{total}`\n🟢 Open tickets: `{opened}`\n⭐ Reviews: `{reviews}`\n📊 Average rating: `{f"{avg:.2f}/5" if avg else "N/A"}`')

# Server-side slash commands for setup convenience
@bot.tree.command(name='publish_ticket_panel', description='Publish the NRZ EMPIRE ticket panel in this channel')
@app_commands.checks.has_permissions(administrator=True)
async def slash_ticket_panel(interaction: discord.Interaction):
    set_setting('ticket_channel', str(interaction.channel_id))
    await interaction.response.send_message('Publishing ticket panel...', ephemeral=True)
    ok, msg = await publish_panel(interaction.guild, False)
    await interaction.followup.send(('✅ ' if ok else '⚠️ ') + msg, ephemeral=True)

@bot.tree.command(name='publish_review_panel', description='Publish the NRZ EMPIRE review panel in this channel')
@app_commands.checks.has_permissions(administrator=True)
async def slash_review_panel(interaction: discord.Interaction):
    set_setting('review_channel', str(interaction.channel_id))
    await interaction.response.send_message('Publishing review panel...', ephemeral=True)
    ok, msg = await publish_panel(interaction.guild, True)
    await interaction.followup.send(('✅ ' if ok else '⚠️ ') + msg, ephemeral=True)

@bot.event
async def on_ready():
    bot.add_view(TicketPanel()); bot.add_view(TicketControls()); bot.add_view(ReviewPanel())
    try:
        if GUILD_ID:
            guild_obj = discord.Object(id=GUILD_ID)
            bot.tree.copy_global_to(guild=guild_obj)
            await bot.tree.sync(guild=guild_obj)
        else: await bot.tree.sync()
    except Exception as e: print('Slash command sync warning:', repr(e))
    print(f'Logged in as {bot.user} | NRZ EMPIRE Support Bot ready')

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound): return
    if isinstance(error, commands.MissingRequiredArgument): return await ctx.reply('Missing argument. Use `!help`.')
    print('Command error:', repr(error))

if __name__ == '__main__':
    if not TOKEN:
        raise SystemExit('BOT_TOKEN missing. Add your Discord bot token to .env')
    bot.run(TOKEN)
