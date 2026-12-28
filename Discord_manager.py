# -*- coding: utf-8 -*-
# “Discord” is susceptible to be a keyword used elsewhere → this file is named Discord_manager.py

import discord
from discord.ext import commands
from discord.ext import tasks
import traceback
import time
import datetime
import asyncio
import aiohttp
from urllib.parse import quote
import os
import re

from Config_manager import Config, L10n
import Gears
import DB_manager
import History

intents = discord.Intents.default()
# Allows to receive member join/leave events
intents.members = True
# Allows to listen to messages events and provides metadata
intents.messages = True
# Allows to read the content of messages
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

IRC_enabled = Config["Enabled_sections"]["IRC"]
if IRC_enabled:
	import IRC_manager
Users_enabled = Config["Enabled_sections"]["Users"]
Users_table = None
if Users_enabled:
	Users_table = Config["Users"]["Table"]
# Times are stored in UTC in the DB
UTC = datetime.timezone.utc
Local_TZ = Config["Local_time_zone"]
HTTP_session = None
Users_buffers = {}
Map_pending_downloads = {}

###############################################################################
# General
###############################################################################

async def Init_webhooks():
	global HTTP_session
	HTTP_session = aiohttp.ClientSession()

# Event triggered when the bot has connected to Discord
@bot.event
async def on_ready():
	await Gears.Start_bot()

@bot.event
async def on_command(Context):
	print(f"Running command: {Context.command}")

# Exceptions in the event handlers of discord.py are swallowed, unless explicitly logged.
# As Discord bots are long-running services, it wouldn’t be acceptable for one exception in one
# event to crash or disconnect the bot, or require it to be restarted. That’s why discord.py
# prioritizes fault isolation over strict failure.
# But for development, it’s not convenient. So when not in prod, we enable exceptions in events.
@bot.event
async def on_error(event, *args, **kwargs):
	traceback.print_exc()

# Global command error handler
@bot.event
async def on_command_error(Context, Error):
	Expected_command_errors = (
			commands.CommandNotFound, commands.CommandOnCooldown, commands.CheckFailure,
			commands.MissingPermissions, commands.BotMissingPermissions,
			commands.MissingRequiredArgument, commands.BadArgument
	)
	# Expected errors are send to Discord, so that they’re visible instead of being silently ignored
	if isinstance(Error, Expected_command_errors):
		await Context.send(f"Command error: {Error}")
	# For unexpected exception, print the traceback on the console
	else:
		print(f"[Discord] Unexpected command error:")
		traceback.print_exception(type(Error), Error, Error.__traceback__)
	# Relay the error to IRC
	if not IRC_enabled:
		return
	Bridge = Get_bridge_by_Discord_chan_ID(Context.channel.id)
	if not Bridge:
		return
	IRC_chan = Bridge.get("IRC_chan")
	if not IRC_chan:
		return
	IRC_instance = IRC_manager.GCI()
	if IRC_instance:
		Author = Context.author.display_name
		# Relay on IRC the command that caused the error
		await IRC_instance.Relay_Discord_message(IRC_chan, Author, Context.message.content)
		await IRC_instance.Safe_message(IRC_chan, f"Command error: {Error}")

async def Shutdown_Discord():
	global HTTP_session
	print("[Discord] Disconnecting…")
	await bot.close()
	print(f"[Discord] {bot.is_closed()=}")
	if HTTP_session:
		await HTTP_session.close()
		if HTTP_session.closed:
			print("[Discord] HTTP session closed.")
		# Prevent reuse after closing
		HTTP_session = None

###############################################################################
# Chans
###############################################################################

def Get_bridge_by_Discord_chan_ID(Discord_ID):
	IRC_bridges = Config.get("IRC_bridges")
	if IRC_bridges:
		for Bridge in IRC_bridges:
			if IRC_bridges[Bridge]["Discord_ID"] == Discord_ID:
				return IRC_bridges[Bridge]
	return None

def Get_bridge_by_IRC_chan(IRC_chan):
	# If IRC_chan doesn’t exist in Config["IRC_bridges"] → returns None
	return Config["IRC_bridges"].get(IRC_chan.lstrip("#"))

@bot.event
async def on_guild_channel_create(Chan):
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Chan.guild.id)
	if not Infos_server or not Infos_server["History"]["Enable"]:
		return
	Chans_table = Infos_server["History"]["Chans_table"]
	DB_manager.Register_Discord_chan(Chans_table, Chan.id, Chan.position, Chan.name)

@bot.event
async def on_guild_channel_update(Before, After):
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(After.guild.id)
	if not Infos_server or not Infos_server["History"]["Enable"]:
		return
	# Ignore changes unrelated to what is stored in the DB
	if Before.position == After.position and Before.name == After.name:
		return
	Chans_table = Infos_server["History"]["Chans_table"]
	DB_manager.Register_Discord_chan(Chans_table, After.id, After.position, After.name)

@bot.event
async def on_guild_channel_delete(Chan):
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Chan.guild.id)
	if not Infos_server or not Infos_server["History"]["Enable"]:
		return
	Chans_table = Infos_server["History"]["Chans_table"]
	DB_manager.Delete_Discord_chan(Chans_table, Chan.id)

###############################################################################
# Users
###############################################################################

@bot.event
async def on_member_join(Member):
	await Send_L10n_log(
			Member.guild.id, "DM_User_join",
			Display_name=Member.display_name, Username=Member.name
	)

# Discord doesn’t provide separate events to distinguish between voluntary departure, and actions by
# the moderators. Therefore on_member_remove() includes cases where members are kicked or banned.
@bot.event
async def on_member_remove(Member):
	await Send_L10n_log(
			Member.guild.id, "DM_User_left",
			Display_name=Member.display_name, Username=Member.name
	)

# on_user_update(Before, After) handles changes to a user’s global avatar.
# on_member_update(Before, After) handles changes to a member’s server-specific avatar
@bot.event
async def on_user_update(Before, After):
	# Ignore updates unrelated to the global avatar
	if Before.avatar == After.avatar:
		return
	# Discord_server corresponds to the Discord.py guild object, and Infos_server is a variable
	# containing information from the config file
	for Discord_server in bot.guilds:
		Member = Discord_server.get_member(After.id)
		if Member is None:
			continue
		Infos_server = Gears.Get_Infos_server_from_Discord_ID(Discord_server.id)
		if not Infos_server or not Infos_server["History"]["Enable"]:
			continue
		await History.Save_Discord_avatar(
				Member, Gears.Get_Discord_pseudo(Member),
				Infos_server["History"]["Storage_folder"], Infos_server["History"]["Storage_URL"],
				Users_table
		)

@tasks.loop(time=datetime.time(hour=0, minute=0, tzinfo=Local_TZ))
async def Send_birthday_messages():
	Today = datetime.datetime.now(Local_TZ).date()
	Birthdays = DB_manager.Users_fetch_birthdays(Users_table, Today.month, Today.day)
	for Discord_ID in Birthdays:
		try:
			Discord_user = bot.get_user(Discord_ID)
			if Discord_user is None:
				Discord_user = await bot.fetch_user(Discord_ID)
			Author_name = Gears.Get_Discord_pseudo(Discord_user)
			Language = Gears.Determine_language(Author_name)
			await Discord_user.send(L10n["DM_Birthday_message"][Language].format(Name=Author_name))
		except (discord.Forbidden, discord.HTTPException) as Error:
			print(f"[Birthdays] Can’t send DM to user with ID {Discord_ID}: {Error}")

def Discord_expiration_for_IRC_user(IRC_pseudo, Users):
	# Default period of one year for unregistered users or users without a preference
	Expiration_period = 365
	for User_ID in Users:
		Infos_user = Users[User_ID]
		if Infos_user["IRC_pseudo"] == IRC_pseudo:
			if Infos_user["Discord_expiration_for_IRC"] is not None:
				Expiration_period = Infos_user["Discord_expiration_for_IRC"]
			break
	return Expiration_period

###############################################################################
# Messages
###############################################################################

# Automatically delete messages relayed from IRC to Discord by the bot. Depending on the user’s
# request : either after one month, one year (default), or not at all
@tasks.loop(hours=24)
async def Delete_expired_IRC_messages_from_Discord():
	Users = DB_manager.Users_fetch_users(Users_table)
	Now = datetime.datetime.now(UTC)
	for Discord_server in bot.guilds:
		Infos_server = Gears.Get_Infos_server_from_Discord_ID(Discord_server.id)
		# Skip servers without enabled message history
		if not Infos_server or not Infos_server["History"]["Enable"]:
			continue
		Messages_table = Infos_server["History"]["Messages_table"]
		try:
			# Messages_potentially_expired() only returns messages between 1 and 12 months old
			Rows = DB_manager.Messages_potentially_expired(Messages_table)
			for Row in Rows:
				Expiration_period = Discord_expiration_for_IRC_user(Row["user"], Users)
				# An expiration period of 0 means no expiration
				if Expiration_period == 0:
					continue
				# Times are stored in UTC in the DB
				Date_creation = Row["creation_date"]
				Message_duration = Now - Date_creation
				if Message_duration > datetime.timedelta(days=Expiration_period):
					Chan_ID = Row["chan_id"]
					# See comment in Gears.Get_target_chans()
					Chan = bot.get_channel(Chan_ID)
					if not Chan:
						Chan = await bot.fetch_channel(Chan_ID)
					Message_ID = Row["message_id"]
					try:
						Message = await Chan.fetch_message(Message_ID)
					# The message may have already been deleted by a moderator
					except discord.NotFound:
						print(
								"[Discord_m] Expired messages: "
								f"Message {Message_ID} was already deleted."
						)
						continue
					# Chans can be deleted, or made private and become inaccessible for the bot
					except discord.Forbidden:
						print(
								"[Discord_m] Expired messages: "
								f"Message {Message_ID} has become inaccessible."
						)
						continue
					DB_manager.Mark_message_expired(Messages_table, Chan_ID, Message_ID)
					# Call Message.delete() once the expiration status has been set in the DB,
					# otherwise on_raw_message_delete() would call Message_deleted() before the
					# message is marked as expired
					await Message.delete()
					print(f"[Discord_m] Deleted expired message {Message_ID}.")
		except Exception as Error:
			print(f"[Discord_m] Error for expired messages: {Error}")

def Split_message(Message):
	# Discord limits message size → split the message into fragments of 2000 characters or less
	Limit = 2000
	Remainder = Message
	Fragments = []
	while len(Remainder) > Limit:
		# Prefer splitting at a newline to preserve formatting
		Where_to_split = Remainder.rfind("\n", 0, Limit)
		# Otherwise → split at the last word boundary
		if Where_to_split == -1:
			Where_to_split = Remainder.rfind(" ", 0, Limit)
		# If no suitable boundary exists → hard split
		if Where_to_split == -1:
			Where_to_split = Limit
		Fragments.append(Remainder[:Where_to_split])
		# Remove leading whitespace created by the split
		Remainder = Remainder[Where_to_split:].lstrip()
	# Add the final fragment (always ≤ Limit, since Message = X fragments of 2000c + a final one)
	if Remainder:
		Fragments.append(Remainder)
	return Fragments

async def Rate_limiter_for_IRC(Buffer_key, Bridge, Author, Author_name):

	await asyncio.sleep(5)
	Buffer = Users_buffers.get(Buffer_key)
	if not Buffer:
		return
	Messages = []
	for _, Message in Buffer["messages"]:
		# Use Split_into_IRC_messages() because the rate limiter needs to reason in terms of
		# messages to be sent over IRC
		Messages.extend(IRC_manager.Split_into_IRC_messages(Message))
	# Nothing to relay
	if not Messages:
		Users_buffers.pop(Buffer_key, None)
		return

	Messages_to_relay = None
	# Discord allows messages of 2000 characters with line breaks, which makes difficult to
	# distinguish between legitimate messages with several paragraphs, and careless copy-pastes. At
	# least the damage will be limited to 10 lines
	if len(Buffer["messages"]) == 1 and len(Messages) <= 10:
		Messages_to_relay = Messages
	# If someone sent up to 3 short messages within 5 seconds
	elif len(Buffer["messages"]) <=3 and len(Messages) <= 3:
		Messages_to_relay = Messages
	else:
		Concatenated_messages = " ".join(Messages)
		Concatenated_messages = IRC_manager.Split_into_IRC_messages(Concatenated_messages)
		# If the concatenation of messages sent by an user within 5 seconds represents no more than
		# 5 IRC messages
		if len(Concatenated_messages) <= 5:
			Messages_to_relay = Concatenated_messages
	if Messages_to_relay is not None:
		IRC_instance = IRC_manager.GCI()
		for Message in Messages_to_relay:
			if IRC_instance:
				await IRC_instance.Relay_Discord_message(Bridge["IRC_chan"], Author_name, Message)
	else:
		Targets = await Gears.Get_target_chans(Bridge["Discord_ID"])
		Language = Gears.Determine_language(Author_name)
		Output = f"{Author.mention} " + L10n["DM_Error_too_many_messages"][Language]
		await Gears.Send(Targets, Output)

	# Cleanup buffer once decision is made
	Users_buffers.pop(Buffer_key, None)

@bot.event
async def on_message(Message):

	Infos_server = None
	# For now, DMs aren’t included in the history
	if Message.guild is not None:
		Infos_server = Gears.Get_Infos_server_from_Discord_ID(Message.guild.id)
	History_enabled = Infos_server and Infos_server["History"]["Enable"]
	Chan_ID = Message.channel.id
	Bridge = None
	if IRC_enabled:
		Bridge = Get_bridge_by_Discord_chan_ID(Chan_ID)
	Author = Message.author
	Author_name = Gears.Get_Discord_pseudo(Author)
	if Message.type == discord.MessageType.pins_add:
		Text = Message.system_content
	else:
		Text = Message.content
	# Handled via on_member_join()
	if Message.type == discord.MessageType.new_member:
		return

	Relayed_message = False
	# If the message comes from IRC to Discord, through a webhook
	if Message.webhook_id is not None:
		Relayed_message = True
	# If the message comes from IRC to Discord, without a webhook
	if Author == bot.user and Bridge and Text.startswith("<**"):
		Match = re.match(r"<\*\*(.*?)\*\*>\s*(.*)", Text)
		if Match:
			Relayed_message = True
			Author_name = Match.group(1)
			Text = Match.group(2)

	if History_enabled:
		Storage_folder = Infos_server["History"]["Storage_folder"]
		await History.Message_added(
				Infos_server["History"]["Messages_table"],
				Storage_folder, Author_name, Chan_ID, Message, Text, Relayed_message
		)
		# No point in saving avatars for messages relayed via webhook, because they all have the
		# same Author.id (Message.author.id), regardless of the IRC author
		if not Relayed_message:
			await History.Save_Discord_avatar(
					Author, Author_name, Storage_folder, Infos_server["History"]["Storage_URL"],
					Users_table
			)

	Reactions_table = Get_Reactions_table_from_Infos_server(Infos_server)
	# Don’t count what comes from the bot
	if Reactions_table and Author != bot.user:
		for Emoji in Infos_server["Reactions_counting"]["Emojis"]:
			if Emoji in Message.content:
				await Addition_of_reactions(
						Infos_server, Chan_ID, Message.id,
						Author, "Addition_message", Emoji, Message.content.count(Emoji)
				)

	# Commands must begin with a letter, don’t react to “!!!” or “!?”
	if re.match(r"^![A-Za-z]+", Text):
		# IRC commands
		if Relayed_message:
			from Commands_manager import IRC_dispatcher
			await IRC_dispatcher(Bridge, Author_name, Text)
		# Discord commands
		else:
			await bot.process_commands(Message)
		return

	# If the command was !quit, no need to continue
	if Gears.Shutdown_in_progress.is_set():
		return
	# If IRC is disabled, or if the message comes from a Discord chan that doesn’t have a bridge to
	# an IRC chan
	if not Bridge:
		return
	# Don’t relay on IRC what’s already coming from IRC
	if Relayed_message:
		return
	# After this point, the bot ignores its own messages
	if Author == bot.user:
		return

	# Prepare the message, and relay it from Discord to IRC
	Text = Message.clean_content.strip()
	# If the Discord message has attachments, add their URLs at the end
	if Message.attachments:
		# If there’s no message, no need to put a | before the URLs
		if Text:
			Text += " | "
		# Ensure base ends with exactly one "/"
		if History_enabled:
			URL_base = Infos_server["History"]["Storage_URL"].rstrip("/") + "/"
		Urls = []
		for Attachment in Message.attachments:
			Filenames_map = Map_pending_downloads.get(Attachment.id)
			# If the history isn’t enabled, the files won't be in Map_pending_downloads anyway
			if Filenames_map:
				# URL-encode safely
				URL = URL_base + quote(Filenames_map["Destination_filename"])
			else:
				URL = Attachment.url
			Urls.append(URL)
		Text += " | ".join(Urls)
	print(f"[D] <{Author_name}> {Text}")
	# To prevent (or rather limit) flood towards IRC
	Now = time.monotonic()
	Buffer_key = (Author.id, Chan_ID)
	# Get the existing entry for this message, or create a new one if it doesn’t exist
	Buffer = Users_buffers.setdefault(Buffer_key, {"messages": [], "task": None})
	Buffer["messages"].append((Now, Text))
	# Start the rate limiter only once
	if Buffer["task"] is None:
		# Attach the task to discord.py’s managed loop
		Buffer["task"] = bot.loop.create_task(
				Rate_limiter_for_IRC(Buffer_key, Bridge, Author, Author_name)
		)

async def Get_avatar_URL(Discord_server, Infos_server, IRC_nick, Infos_user):
	# IRC will always be enabled when this function runs, since it’s called from Relay_IRC_message()
	Avatar_URL = None
	if not Discord_server:
		return Avatar_URL
	History_enabled = Infos_server and Infos_server["History"]["Enable"]
	Storage_folder = None
	if History_enabled:
		Storage_folder = Infos_server["History"]["Storage_folder"]
	if Infos_user:
		Avatar_URL = Infos_user.get("Avatar_URL")
		# If this IRC user has no avatar URL stored in the DB, they could have a Discord ID stored.
		# If they had only a Discord username, Relay_IRC_message() will have retrieved the ID. If
		# there is a Discord ID, check whether that Discord account has an avatar.
		if not Avatar_URL and Infos_user["Discord_ID"]:
			Discord_user = await Gears.Get_Discord_user_on_server(Discord_server, Infos_user)
			if Discord_user:
				Avatar_URL = Discord_user.display_avatar.url
	# If this IRC user has no record in the DB, or if their record contains neither an avatar URL
	# nor a Discord ID
	if not Avatar_URL and Storage_folder:
		Avatar_folder = os.path.join(Storage_folder, "avatars")
		if not os.path.exists(Avatar_folder):
			try:
				os.makedirs(Avatar_folder, exist_ok=True)
			except OSError as Error:
				print(f"[Discord_m] Error: Failed to create {Avatar_folder}: {Error}")
				sys.exit(1)
		Avatar_filename = f"{IRC_nick}.png"
		Avatar_path = os.path.join(Avatar_folder, Avatar_filename)
		# If a new avatar for an IRC user is placed directly in Storage_folder, the old avatar can
		# remain in Discord’s cache for a while
		if not os.path.exists(Avatar_path):
			# Generate RoboHash URL: can use username, ID, or any stable seed.
			# Styles are available: ”robohash.org/<Seed>.png?set=setX”, where X can be:
			#	1) robots (default)
			#	2) monsters
			Avatar_URL = f"https://robohash.org/{IRC_nick}.png?set=set1&size=150x150"
			async with aiohttp.ClientSession() as Session:
				async with Session.get(Avatar_URL) as Response:
					if Response.status == 200:
						with open(Avatar_path, "wb") as File:
							File.write(await Response.read())
		# Ensure base ends with exactly one "/"
		URL_base = Infos_server["History"]["Storage_URL"].rstrip("/") + "/"
		Avatar_URL = URL_base + "avatars/" + quote(Avatar_filename)
	return Avatar_URL

async def Relay_IRC_message(IRC_chan, IRC_nick, Message):

	if Gears.Shutdown_in_progress.is_set():
		return
	Bridge = Get_bridge_by_IRC_chan(IRC_chan)
	if not Bridge:
		return
	Discord_server = None
	Infos_server = None
	Targets = await Gears.Get_target_chans(Bridge["Discord_ID"])
	if Targets["Discord_chan"] and Targets["Discord_chan"].guild:
		Discord_server = Targets["Discord_chan"].guild
		Infos_server = Gears.Get_Infos_server_from_Discord_ID(Discord_server.id)
	History_enabled = Infos_server and Infos_server["History"]["Enable"]
	if History_enabled:
		Storage_folder = Infos_server["History"]["Storage_folder"]
	Files_for_Discord = []

	Pattern_URL = r"https?://\S+"
	URLs = re.findall(Pattern_URL, Message)
	URLs = [Gears.Clean_URL(URL) for URL in URLs]
	if URLs:
		Files_to_download = []
		for URL in URLs:
			Filename = os.path.basename(URL.split("?")[0])
			Filename = Gears.Normalize_filename(Filename)
			if not Filename:
				Filename = "Image_from_IRC"
			Files_to_download.append({
					"URL": URL,
					"Destination_filename": Filename
			})
		# If history isn’t enabled, relay the links as-is on Discord
		if History_enabled and len(Files_to_download) > 0:
			Other_sources_folder = os.path.join(Storage_folder, "other_sources")
			Max_size = 52428800 # 50 MB
			# Download the files so that they’ll be already present in the other_sources folder, to
			# avoid keeping a version potentially degraded by Discord
			Check_images = True
			Downloaded_files = await History.Download_files(
					Infos_server["History"]["Messages_table"], Other_sources_folder,
					Files_to_download, Max_size, Check_images
			)
			for Downloaded_file in Downloaded_files:
				Content_type = Downloaded_file["Content_type"]
				if not Content_type.startswith("image/"):
					continue
				Filename = Downloaded_file["Filename"]
				File_path = os.path.join(Other_sources_folder, Filename)
				_, Extension = os.path.splitext(Filename)
				if not Extension:
					Old_file_path = os.path.join(Other_sources_folder, Filename)
					# "image/format" → Filename + ".format"
					Filename += "." + Content_type.removeprefix("image/")
					File_path = os.path.join(Other_sources_folder, Filename)
					os.rename(Old_file_path, File_path)
				Files_for_Discord.append(discord.File(File_path))
				# Remove the image URL from the message
				Message = Message.replace(Downloaded_file["URL"], "")

	Message = IRC_manager.Translate_IRC_formatting_to_Discord(Message)
	Message = IRC_manager.Escape_Discord_formatting(Message)

	Infos_user = None
	if Users_enabled:
		Users = DB_manager.Users_fetch_users(Users_table)
		for User in Users.values():
			if User["IRC_pseudo"] == IRC_nick:
				Infos_user = User
				break
		if Infos_user:
			# If a user have a Discord ID saved in the DB, but they have changed their username on
			# Discord, while the DB still contains the previous username
			if Infos_user["Discord_ID"]:
				Discord_user = None
				if Discord_server:
					Discord_user = await Gears.Get_Discord_user_on_server(
							Discord_server, Infos_user
					)
					if Discord_user:
						Current_username = Discord_user.name
						Previous_username = Infos_user["Discord_username"]
						if Current_username != Previous_username:
							print(
									"[Discord_m] Warning: Discord username mismatch for IRC user "
									f"“{IRC_nick}”: the DB contains “{Previous_username}”, but the "
									f"user with Discord user ID {Discord_user.id} currently uses "
									f"“{Current_username}”."
							)
			# If the user has a Discord username saved in the DB, but their record doesn’t contain
			# the Discord ID yet, then retrieve and store it. This will save the bot administrator
			# from having to enable the developer mode just to fill in users’ Discord IDs.
			if Discord_server and Infos_user["Discord_username"] and not Infos_user["Discord_ID"]:
				# Search in the bot’s cache using the Discord username
				Discord_user = discord.utils.get(
						Discord_server.members, name=Infos_user["Discord_username"]
				)
				Server_name = Infos_server["Name"] if Infos_server else Discord_server.name
				if not Discord_user:
					try:
						# Retrieve the server’s members (expensive for large servers), then search
						# by username
						async for Member in Discord_server.fetch_members(limit=None):
							if Member.name == Infos_user["Discord_username"]:
								Discord_user = Member
								break
					except discord.Forbidden:
						print(
								"[Discord_m] Error: While retrieving the member list of server "
								f"{Server_name}: permission denied."
						)
					except discord.HTTPException as Error:
						print(
								"[Discord_m] Error: Failed to retrieve the member list of server "
								f"{Server_name}: {Error}"
						)
				# Store the Discord ID
				if Discord_user:
					Infos_user["Discord_ID"] = Discord_user.id
					DB_manager.Users_manage_user(Users_table, "Update", Infos_user)
				else:
					print(
							f"[Discord_m] Error: While handling IRC user “{IRC_nick}”: the DB "
							"indicates that this IRC user should be matched with the Discord user "
							f"“{Infos_user['Discord_username']}”, but there is no user with this "
							f"Discord username on the server {Server_name}."
					)

	Webhook_URL = Bridge.get("Webhook")
	if Webhook_URL:
		Webhook = discord.Webhook.from_url(Webhook_URL, session=HTTP_session)
		Author_name = IRC_nick
		if Infos_user and Infos_user["Pseudo_displayed_on_Discord"]:
			Author_name = Infos_user["Pseudo_displayed_on_Discord"]
		Avatar_URL = await Get_avatar_URL(Discord_server, Infos_server, IRC_nick, Infos_user)
		try:
			Sent_message = await Webhook.send(
					Message, username=Author_name, avatar_url=Avatar_URL, files=Files_for_Discord,
					# Doesn’t affect images explicitly uploaded
					suppress_embeds=True,
					# Without that, Discord doesn’t return the created message
					wait=True
			)
		except aiohttp.client_exceptions.ServerDisconnectedError:
			print(f"Relay failed: {IRC_nick=} {Message=}")
			traceback.print_stack()
			return
	else:
		Chan = bot.get_channel(Bridge["Discord_ID"])
		if not Chan:
			Chan = await bot.fetch_channel(Bridge["Discord_ID"])
		Message = f"<**{IRC_nick}**> {Message}"
		Sent_message = await Chan.send(Message, files=Files_for_Discord, suppress_embeds=True)

	if Sent_message and len(Sent_message.attachments) > 0:
		for Index, Attachment in enumerate(Sent_message.attachments):
			# Files_for_Discord was built in the same order since Discord preserves attachment order
			Attachment_id = Attachment.id
			# In this case, Destination_filename points to the original filename in other_sources
			Original_filename = Files_to_download[Index]["Destination_filename"]
			Register_original_in_MPD(Attachment_id, Storage_folder, Original_filename)

@bot.event
async def on_raw_message_edit(Payload):
	if Payload.guild_id is None:
		return
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Payload.guild_id)
	if not Infos_server or not Infos_server["History"]["Enable"]:
		return
	History.Message_edited(
			Infos_server["History"]["Messages_table"], Infos_server["History"]["Storage_folder"],
			Payload.message_id, Payload.data
	)

@bot.event
async def on_raw_message_delete(Payload):
	Server_ID = Payload.guild_id
	if Server_ID is None:
		return
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Server_ID)
	if not Infos_server:
		return
	Message_ID = Payload.message_id
	if Infos_server["History"]["Enable"]:
		History.Message_deleted(
				Infos_server["History"]["Messages_table"],
				Infos_server["History"]["Storage_folder"],
				Message_ID
		)
	Reactions_table = Get_Reactions_table_from_Infos_server(Infos_server)
	if Reactions_table:
		Chan_ID = Payload.channel_id
		Reactions = DB_manager.Reactions_fetch(Reactions_table, Chan_ID, Message_ID)
		DB_manager.Reactions_clear(Reactions_table, Chan_ID, Message_ID)
		Message_link = f"https://discord.com/channels/{Server_ID}/{Chan_ID}/{Message_ID}"
		for Reaction in Reactions:
			Emoji = Reaction["emoji"]
			Number = Reaction["count"]
			# When there’s only one emoji don’t display “1”, but “a” or its localized equivalent
			if Number == 1:
				Server_language = Infos_server["Default_language"]
				Number = L10n[f"RC_{Emoji}_Only_one"][Server_language]
			await Send_L10n_log(Server_ID, f"RC_{Emoji}_Deletion_message", Number=Number)

###############################################################################
# Logging chan
###############################################################################

async def Send_log(Infos_server, Message):
	if Infos_server["Log_chan_ID"]:
		Targets = await Gears.Get_target_chans(Infos_server["Log_chan_ID"])
		await Gears.Send(Targets, Message)

async def Send_L10n_log(Discord_server_ID, Translation_key, **Format_args):
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Discord_server_ID)
	Server_language = Infos_server["Default_language"]
	if not Infos_server:
		return
	Output = L10n[Translation_key][Server_language]
	Output = Output.format(**Format_args)
	await Send_log(Infos_server, Output)

###############################################################################
# Reactions
###############################################################################

def Get_Reactions_table_from_Infos_server(Infos_server):
	Table = None
	Reactions_counting = Infos_server and Infos_server.get("Reactions_counting")
	if Reactions_counting and Reactions_counting["Enable"]:
		Table = Reactions_counting["Table"]
	return Table

async def Addition_of_reactions(Infos_server, Chan_ID, Message_ID, Author, Source, Emoji, Number=1):
	Server_ID = Infos_server["Discord_ID"]
	Server_language = Infos_server["Default_language"]
	Targets = await Gears.Get_target_chans(Chan_ID)
	Message_link = f"https://discord.com/channels/{Server_ID}/{Chan_ID}/{Message_ID}"
	if Source == "Addition_reaction":
		Send_error_message = True
	if Source == "Addition_message":
		Send_error_message = False
	Only_count_modos = Infos_server["Reactions_counting"]["Emojis"][Emoji]["Only_moderators"]
	Author_is_modo = isinstance(Author, discord.Member) and \
			(Author.guild_permissions.administrator or Author.guild_permissions.manage_messages)
	if Only_count_modos and not Author_is_modo:
		if Send_error_message:
			Output = L10n[f"RC_{Emoji}_Error_only_count_moderators"][Server_language].format(
					Display_name=Author.display_name, Message_link=Message_link
			)
			await Gears.Send(Targets, Output)
		return
	Only_count_owner = Infos_server["Reactions_counting"]["Emojis"][Emoji]["Only_owner"]
	Author_is_owner = isinstance(Author, discord.Member) and \
			(Author.name == Config["Discord"]["Bot_owner"] or \
			Author.global_name == Config["Discord"]["Bot_owner"])
	if Only_count_owner and not Author_is_owner:
		if Send_error_message:
			Output = L10n[f"RC_{Emoji}_Error_only_count_owner"][Server_language].format(
					Display_name=Author.display_name, Message_link=Message_link
			)
			await Gears.Send(Targets, Output)
		return
	Reactions_table = Infos_server["Reactions_counting"]["Table"]
	Date = datetime.datetime.now(UTC)
	DB_manager.Reactions_addition(Reactions_table, Date, Chan_ID, Message_ID, Emoji, Number)
	# When there’s only one emoji don’t display “1”, but “a” or its localized equivalent
	if Number == 1:
		Number = L10n[f"RC_{Emoji}_Only_one"][Server_language]
	await Send_L10n_log(
			Server_ID, f"RC_{Emoji}_{Source}",
			Display_name=Author.display_name, Number=Number, Message_link=Message_link
	)
	Action = Infos_server["Reactions_counting"]["Emojis"][Emoji].get("Action")
	if Action:
		Plugin = Gears.Loaded_plugins[Action["Plugin"]]
		Function = getattr(Plugin, Action["Name"])
		await Function(Infos_server, Targets)

@bot.event
async def on_raw_reaction_add(Payload):
	Server_ID = Payload.guild_id
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Server_ID)
	Reactions_enabled = Get_Reactions_table_from_Infos_server(Infos_server)
	if Reactions_enabled:
		Emoji = str(Payload.emoji)
		if Emoji in Infos_server["Reactions_counting"]["Emojis"]:
			await Addition_of_reactions(
					Infos_server, Payload.channel_id, Payload.message_id,
					Payload.member, "Addition_reaction", Emoji
			)

@bot.event
async def on_raw_reaction_remove(Payload):
	Server_ID = Payload.guild_id
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Server_ID)
	Reactions_table = Get_Reactions_table_from_Infos_server(Infos_server)
	if Reactions_table:
		Chan_ID = Payload.channel_id
		Message_ID = Payload.message_id
		Message_link = f"https://discord.com/channels/{Server_ID}/{Chan_ID}/{Message_ID}"
		Emoji = str(Payload.emoji)
		Reaction_is_present = DB_manager.Reactions_deletion(
				Reactions_table, Chan_ID, Message_ID, Emoji
		)
		if Reaction_is_present:
			await Send_L10n_log(
					Server_ID, f"RC_{Emoji}_Deletion_reaction", Message_link=Message_link
		)

@bot.event
async def on_raw_reaction_clear_emoji(Payload):
	Server_ID = Payload.guild_id
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Server_ID)
	Reactions_table = Get_Reactions_table_from_Infos_server(Infos_server)
	if Reactions_table:
		Chan_ID = Payload.channel_id
		Message_ID = Payload.message_id
		Message_link = f"https://discord.com/channels/{Server_ID}/{Chan_ID}/{Message_ID}"
		Emoji = str(Payload.emoji)
		DB_manager.Reactions_clear(Reactions_table, Chan_ID, Message_ID, Emoji)
		await Send_L10n_log(Server_ID, f"RC_Clear_one", Emoji=Emoji, Message_link=Message_link)

@bot.event
async def on_raw_reaction_clear(Payload):
	Server_ID = Payload.guild_id
	Infos_server = Gears.Get_Infos_server_from_Discord_ID(Server_ID)
	Reactions_table = Get_Reactions_table_from_Infos_server(Infos_server)
	if Reactions_table:
		Chan_ID = Payload.channel_id
		Message_ID = Payload.message_id
		Message_link = f"https://discord.com/channels/{Server_ID}/{Chan_ID}/{Message_ID}"
		DB_manager.Reactions_clear(Reactions_table, Chan_ID, Message_ID)
		await Send_L10n_log(Server_ID, f"RC_Clear_all", Message_link=Message_link)

###############################################################################
# Files
###############################################################################

# Register the original filename in Map_pending_downloads
def Register_original_in_MPD(Attachment_id, Storage_folder, Original_filename):
	global Map_pending_downloads
	Entry = Map_pending_downloads.setdefault(Attachment_id, {})
	Entry["Storage_folder"] = Storage_folder
	Entry["Original_filename"] = Original_filename

# Register the destination filename in Map_pending_downloads
def Register_destination_in_MPD(Attachment_id, Storage_folder, Destination_filename):
	global Map_pending_downloads
	Entry = Map_pending_downloads.setdefault(Attachment_id, {})
	Entry["Storage_folder"] = Storage_folder
	Entry["Destination_filename"] = Destination_filename

# Handling files whose names have been changed by Discord: check once a day if there are files in
# the folder other_sources, and if so, overwrite the Discord version with the original file.
#	The files whose names aren’t modified by Discord will be managed in History.py, but others will
#	remain in the folder other_sources. Original filenames can’t be known from History.py, it’s
#	called by on_message() via History.Message_added(). And handling files with modified names here
#	in Discord_manager.py, either inside on_message() or at the end of Relay_IRC_message(), that
#	comes across a race condition.
@tasks.loop(hours=24)
async def Reconcile_downloaded_files():

	global Map_pending_downloads
	try:

		# list() prevents runtime modification errors
		for Attachment_id, Filenames_map in list(Map_pending_downloads.items()):
			if not Filenames_map or "Original_filename" not in Filenames_map or \
					"Storage_folder" not in Filenames_map or \
					"Destination_filename" not in Filenames_map:
				continue
			Storage_folder = Filenames_map["Storage_folder"]
			if not os.path.exists(Storage_folder):
				print(f"[Discord_m] Warning: Storage folder {Storage_folder} isn’t accessible.")
				sys.exit(1)
			Other_sources_folder = os.path.join(Storage_folder, "other_sources")
			if not os.path.exists(Other_sources_folder):
				print(f"[Discord_m] Creating the folder for other sources attachments.")
				try:
					os.makedirs(Other_sources_folder, exist_ok=True)
				except OSError as Error:
					print(f"[Discord_m] Error: Failed to create {Other_sources_folder}: {Error}")
					sys.exit(1)
			if not os.access(Other_sources_folder, os.W_OK):
				print(f"[Discord_m] Error: No write permission in {Other_sources_folder}")
				sys.exit(1)
			Original_path = os.path.join(Other_sources_folder, Filenames_map["Original_filename"])
			Destination_path = os.path.join(Storage_folder, Filenames_map["Destination_filename"])

			# Address the rare cases where the task runs precisely when a file with a name modified
			# by Discord is being processed in History.py. If the file has already been downloaded
			# in other_sources, but hasn’t yet passed through Discord, then the task could move the
			# original from other_sources to Storage_folder, just before the version from Discord
			# arrives in Storage_folder.
			# If this confluence of circumstances occurs, don’t deal with this file this time. It’ll
			# be processed during the next execution of the task.
			if not os.path.exists(Destination_path):
				continue

			if os.path.exists(Original_path):
				try:
					# Replace the file downloaded from Discord with the original one
					os.replace(Original_path, Destination_path)
				except OSError as Error:
					print(
							"[Discord_m] Error: Could not replace "
							f"{Destination_path} with {Original_path}: {Error}"
					)
					continue

			# If the file was in other_sources: once processed, its key is no longer needed.
			# If the file wasn’t there: that means its name wasn’t changed by Discord, and it had
			# already been moved in Storage_folder by History.py. So we can also delete its key.
			del Map_pending_downloads[Attachment_id]

	except Exception as Error:
		print(f"[Discord_m] Reconcile_downloaded_files(): {Error}")
