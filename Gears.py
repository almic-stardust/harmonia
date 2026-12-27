# -*- coding: utf-8 -*-

import discord
from discord.ext import tasks
import importlib
import asyncio
import datetime
from zoneinfo import ZoneInfo
import os
import re

from Config_manager import Config
import Discord_manager

Loaded_plugins = {}
Shutdown_in_progress = asyncio.Event()
Startup_failed = asyncio.Event()
UTC = datetime.timezone.utc
Local_TZ = Config["Local_time_zone"]
List_of_servers = {}
for Server in Config["Discord_servers"]:
	ID = int(Server["Discord_ID"])
	List_of_servers[ID] = Server
IRC_enabled = Config["Enabled_sections"]["IRC"]
if IRC_enabled:
	import IRC_manager
	IRC_task = None
History_sync_tasks = {}
Users_enabled = Config["Enabled_sections"]["Users"]
if Users_enabled:
	Users_table = Config["Users"]["Table"]
	# Don’t add non-essential circular dependencies to this module
	from DB_manager import Users_fetch_users
	Users = Users_fetch_users(Users_table)

###############################################################################
# Startup
###############################################################################

async def Start_bot():

	# Don’t add non-essential circular dependencies to this module
	from DB_manager import Register_Discord_chan, Get_registered_Discord_chans, Delete_Discord_chan

	# Ensure async errors are visible (by default, discord.py silently drop task errors)
	Loop = asyncio.get_running_loop()
	Loop.set_exception_handler(lambda loop, context: print("ASYNC ERROR:", context))

	if len(Discord_manager.bot.guilds) == 0:
		print("[Discord] Bot is not yet in any server.")
		Startup_failed.set()
		return
	print(f"[Discord] Logged in as {Discord_manager.bot.user}")

	# Verifications for each Discord server
	for Server_ID, Infos_server in List_of_servers.items():

		# Verify logging chans
		Log_chan_ID = Infos_server.get("Log_chan_ID")
		if not Log_chan_ID:
			continue
		try:
			Log_chan = await Discord_manager.bot.fetch_channel(Log_chan_ID)
			if Log_chan.guild.id != Server_ID:
				print(
						f"[Discord] Error: The logging chan {Log_chan_ID} configured for server "
						f"“{Infos_server['Name']}” belongs to another server."
				)
				Startup_failed.set()
				return
		except (discord.NotFound, discord.Forbidden):
			print(
					f"[Discord] Error: The logging chan {Log_chan_ID} configured for server "
					f"“{Infos_server['Name']}” doesn’t exist, or the bot doesn’t have "
					"permission to access it."
			)
			Startup_failed.set()
			return
		except discord.HTTPException as Error:
			print(
				f"[Discord] Error: Couldn’t verify logging chan {Log_chan_ID} for server "
				f"“{Infos_server['Name']}”: {Error}"
			)
			Startup_failed.set()
			return

		# Synchronize all chans, so the DB can recover from missed events or temporary
		# disconnections
		Connected_server = Discord_manager.bot.get_guild(Server_ID)
		if not Connected_server or not Infos_server["History"]["Enable"]:
			continue
		Chans_table = Infos_server["History"]["Chans_table"]
		Current_chan_IDs = set()
		for Chan in Connected_server.channels:
			Register_Discord_chan(Chans_table, Chan.id, Chan.position, Chan.name)
			Current_chan_IDs.add(Chan.id)
		Registered_chan_IDs = Get_registered_Discord_chans(Chans_table)
		for Chan_ID in Registered_chan_IDs:
			if Chan_ID not in Current_chan_IDs:
				Delete_Discord_chan(Chans_table, Chan_ID)

	# Start background tasks
	if Users_enabled:
		if not Synchronize_users.is_running():
			Synchronize_users.start()
		if Config["Users"]["Birthday_messages"] and not Send_birthday_messages.is_running():
			Send_birthday_messages.start()

	if IRC_enabled:
		global IRC_task
		# Start IRC loop only once
		if IRC_task is None or IRC_task.done():
			IRC_task = asyncio.create_task(IRC_manager.Run_IRC_loop())
		for Infos_server in List_of_servers.values():
			History_enabled = Infos_server["History"]["Enable"]
			if History_enabled and not Discord_manager.Reconcile_downloaded_files.is_running():
				Discord_manager.Reconcile_downloaded_files.start()
			if not Discord_manager.Delete_expired_IRC_messages_from_Discord.is_running():
				if History_enabled and Users_enabled:
					Discord_manager.Delete_expired_IRC_messages_from_Discord.start()

###############################################################################
# Shutdown
###############################################################################

async def Stop_bot():

	if Shutdown_in_progress.is_set():
		return
	global History_sync_tasks
	print("Shutdown initiated…")
	Shutdown_in_progress.set()

	# Stop background tasks
	if Users_enabled:
		if Synchronize_users.is_running():
			Synchronize_users.cancel()
			try:
				await Synchronize_users.get_task()
			except asyncio.CancelledError:
				pass
			except Exception as Error:
				print(f"Error while stopping users synchronization: {Error}")
		if Send_birthday_messages.is_running():
			Send_birthday_messages.cancel()
			try:
				await Send_birthday_messages.get_task()
			except asyncio.CancelledError:
				pass
			except Exception as Error:
				print(f"Error while stopping birthday messages: {Error}")
	if IRC_enabled:
		if Discord_manager.Reconcile_downloaded_files.is_running():
			Discord_manager.Reconcile_downloaded_files.cancel()
			try:
				await Discord_manager.Reconcile_downloaded_files.get_task()
			except asyncio.CancelledError:
				pass
			except Exception as Error:
				print(f"Error while stopping Reconcile_downloaded_files(): {Error}")
		if Discord_manager.Delete_expired_IRC_messages_from_Discord.is_running():
			Discord_manager.Delete_expired_IRC_messages_from_Discord.cancel()
			try:
				await Discord_manager.Delete_expired_IRC_messages_from_Discord.get_task()
			except asyncio.CancelledError:
				pass
			except Exception as Error:
				print(f"Error while stopping Delete_expired_IRC_messages_from_Discord(): {Error}")
		# Stop IRC loop
			global IRC_task
			# Disconnect from IRC
			IRC_instance = IRC_manager.Get_instance()
			if IRC_instance:
				try:
					await IRC_instance.Shutdown_IRC()
				except Exception as Error:
					print(f"[IRC] Error during shutdown: {Error}")
			# Wait for the IRC loop to exit cleanly
			if IRC_task:
				try:
					await IRC_task
				except Exception as Error:
					print(f"[IRC] Error during task loop exit: {Error}")

	# Finally, disconnect from Discord
	await Discord_manager.Shutdown_Discord()
	print("Shutdown complete.")

###############################################################################
# Dates & times
###############################################################################

def Format_datetime(Date, Time_zone, Time_format):
	if Date.tzinfo is None:
		Date = Date.replace(tzinfo=UTC)
	Date = Date.astimezone(Time_zone).strftime(Time_format)
	return Date

###############################################################################
# Plugins
###############################################################################

def Load_plugins():

	if not Config["Enabled_sections"]["Plugins"]:
		return
	Bot_directory = os.path.dirname(os.path.abspath(__file__))
	# Plugins from global level
	Plugins_to_load = Config.get("Plugins", []).copy()

	# Plugins from actions handlers
	for Discord_server in Config["Discord_servers"]:
		Reactions_counting = Discord_server.get("Reactions_counting")
		if not Reactions_counting or not Reactions_counting["Enable"]:
			continue
		for Infos_emoji in Reactions_counting["Emojis"].values():
			Action = Infos_emoji.get("Action")
			if not Action:
				continue
			Plugin = Action["Plugin"]
			# Ensure that duplicates are avoided, because unlike plugins loaded at a global level,
			# where duplicates are prohibited, multiple actions can be linked to the same plugin, or
			# to a plugin that has already been loaded at the global level
			if Plugin not in Plugins_to_load:
				Plugins_to_load.append(Plugin)

	# Import the plugins
	for Plugin in Plugins_to_load:
		Plugin_path = os.path.join(Bot_directory, "plugins", Plugin)
		if not os.path.isfile(Plugin_path):
			print(f"[Config] Error: plugin “{Plugin}” not found.")
			Startup_failed.set()
			return
		try:
			Plugin_name = os.path.splitext(Plugin)[0]
			Loaded_plugins[Plugin] = importlib.import_module(f"plugins.{Plugin_name}")
		except Exception as Error:
			print(f"[Config] Error: Failed to load '{Plugin}': {Error}")
			Startup_failed.set()
			return
	print(f"[Plugins] Loaded plugins: {list(Loaded_plugins.keys())}")

###############################################################################
# Events
###############################################################################

async def Wait_for_events(*Events):
	Tasks = []
	for Event in Events:
		if isinstance(Event, asyncio.Task):
			Tasks.append(Event)
		else:
			Tasks.append(asyncio.create_task(Event))
	First_done, Pending_tasks = await asyncio.wait(Tasks, return_when=asyncio.FIRST_COMPLETED)
	return First_done, Pending_tasks

###############################################################################
# Servers
###############################################################################

def Get_Infos_server_from_Discord_ID(Server_ID):
	# Ignore DMs
	if Server_ID is None:
		return None
	try:
		return List_of_servers.get(int(Server_ID))
	except (TypeError, ValueError):
		return None

###############################################################################
# Users
###############################################################################

# Prevent Get_Discord_pseudo() and Determine_language() from becoming out of sync with the DB
@tasks.loop(time=datetime.time(hour=12, minute=0, second=0, tzinfo=Local_TZ))
async def Synchronize_users():
	global Users
	Users = await asyncio.to_thread(Users_fetch_users, Users_table)
	print("[Gears] Users dictionary synchronized.")

def Get_Discord_pseudo(User):
	# The bot is replying to someone, or saying something on its own
	if User == Discord_manager.bot.user:
		return Config["Discord"].get("Bot_name", "Bot")
	# User.display_name = the server nickname if set, otherwise the global display name if set,
	# otherwise the Discord username
	Author_name = User.display_name
	# If a user has requested that the bot assign them a specific name on Discord, then this name
	# will be used by Discord_manager.bot.Relay_IRC_message(). But for the history and messages
	# transferred to IRC, it’s the IRC nick that needs to be returned.
	if Users_enabled:
		for User_ID in Users:
			Infos_user = Users[User_ID]
			if Infos_user["Pseudo_displayed_on_Discord"] == Author_name:
				Author_name = Infos_user.get("IRC_pseudo", Author_name)
				break
	return Author_name

def Determine_language(User):
	Language = Config["Localization"]["Default_language"]
	if Users_enabled:
		# Don’t add non-essential circular dependencies to this module
		from DB_manager import Users_check_presence
		User_ID = Users_check_presence(Users_table, {"Pseudo": User})
		if User_ID and Users[User_ID]["Language"] in Config["Localization"]["Available_languages"]:
			Language = Users[User_ID]["Language"]
	return Language

async def Get_Discord_user_on_server(Discord_server, Infos_user):
	# get_member() gets the member object from the bot’s cache. fetch_member() gets it from
	# Discord, meaning a network request
	Discord_user = Discord_server.get_member(Infos_user["Discord_ID"])
	if not Discord_user:
		# Needed in case of error messages
		Infos_server = Get_Infos_server_from_Discord_ID(Discord_server.guild_id)
		try:
			Discord_user = await Discord_server.fetch_member(
					Infos_user["Discord_ID"]
			)
		except discord.NotFound:
			print(
					"[Discord_m] Warning: The user with Discord ID "
					f"{Infos_user['Discord_ID']} (previously registered as "
					f"“{Infos_user['Discord_username']}”) is no longer present "
					f"on server {Infos_server['Name']}."
			)
		except discord.Forbidden:
			print(
					f"[Discord_m] Error: While retrieving the user for Discord ID "
					f"{Infos_user['Discord_ID']} on server {Infos_server['Name']}: "
					"permission denied."
			)
	return Discord_user

@tasks.loop(time=datetime.time(hour=0, minute=0, tzinfo=Local_TZ))
async def Send_birthday_messages():
	# Don’t add non-essential circular dependencies to this module
	from DB_manager import Users_fetch_birthdays
	Today = datetime.datetime.now(Local_TZ).date()
	Birthdays = Users_fetch_birthdays(Users_table, Today.month, Today.day)
	for Discord_ID in Birthdays:
		try:
			Discord_user = Discord_manager.bot.get_user(Discord_ID)
			if Discord_user is None:
				Discord_user = await Discord_manager.bot.fetch_user(Discord_ID)
			await Discord_user.send(f"Happy birthday, {Discord_user.display_name}!")
		except (discord.Forbidden, discord.HTTPException) as Error:
			print(f"[Birthdays] Can’t send DM to user with ID {Discord_ID}: {Error}")

###############################################################################
# Chans
###############################################################################

async def Get_target_chans(Discord_ID):
	Targets = {
			# Discord_chan corresponds to the Discord.py chan object
			"Discord_chan": None,
			# IRC_chan corresponds to the IRC chan name
			"IRC_chan": None
	}
	# get_channel() gets the chan object from the bot’s cache. fetch_channel() gets it from
	# Discord, meaning a network request
	Targets["Discord_chan"] = Discord_manager.bot.get_channel(Discord_ID)
	if not Targets["Discord_chan"]:
		Targets["Discord_chan"] = await Discord_manager.bot.fetch_channel(Discord_ID)
	# Only look for an IRC chan when, on Discord’s side, it’s not a DM
	if IRC_enabled and not isinstance(Targets["Discord_chan"], discord.DMChannel):
		Bridge = Discord_manager.Get_bridge_by_Discord_chan_ID(Discord_ID)
		if Bridge:
			Targets["IRC_chan"] = Bridge["IRC_chan"]
	return Targets

###############################################################################
# Messages
###############################################################################

async def Send(Targets, Message, Message_IRC=None):
	"""Send a message both on Discord and IRC (if enabled)"""
	if not Targets["Discord_chan"]:
		print(f"[Gears] Error for Send(): no Discord chan to send to.")
		return
	for Fragment in Discord_manager.Split_message(Message):
		await Targets["Discord_chan"].send(Fragment)
	if IRC_enabled and Targets["IRC_chan"]:
		IRC_instance = IRC_manager.GCI()
		if IRC_instance:
			# If the message to be sent on IRC is different from the message for Discord
			if Message_IRC:
				await IRC_instance.Safe_message(Targets["IRC_chan"], Message_IRC)
			else:
				await IRC_instance.Safe_message(Targets["IRC_chan"], Message)

async def Send_DM(User, Context, Message, Message_IRC=None):
	"""Send a DM on Discord, or on IRC when Context == None"""
	# The user wrote to the bot via Discord, reply via DM
	if Context:
		for Fragment in Discord_manager.Split_message(Message):
			await Context.author.send(Fragment)
	# The user wrote to the bot via IRC, reply via query
	else:
		IRC_instance = IRC_manager.GCI()
		if IRC_instance:
			# If the message to be sent via query is different from the DM on Discord
			if Message_IRC:
				await IRC_instance.Safe_message(User, Message_IRC)
			else:
				await IRC_instance.Safe_message(User, Message)

###############################################################################
# Files
###############################################################################

def Is_URL(Location):
	return str(Location).lower().startswith(("http://", "https://"))

def Normalize_filename(Filename):
	"""Normalize a filename before adding the date prefix"""
	# For files stored on the server, em dashes serve as separators, either after the date prefix or
	# before the duplicate index. So if a filename contains em dashes, they must be replaced.
	Filename = Filename.replace("—", "_")
	# Recover filename when an em dash has been converted to its UTF-8 hexadecimal bytes
	Filename = Filename.replace("E28094", "_")
	# Recover filename when it already contained the YYYYMMDD prefix
	Filename = re.sub(r"^\d{8}_", "", Filename)
	return Filename

def Retrieve_original_filename(Stored_filename):
	"""Revert the modifications made when a filename is stored in the DB, to get back the original
	filename used by Discord"""
	Base_name, File_ext = os.path.splitext(Stored_filename)
	# Remove the date prefix
	Base_name = re.sub(r"^\d{8}—", "", Base_name)
	# Remove the duplicate index suffix (—number)
	Base_name = re.sub(r"—\d+$", "", Base_name)
	return Base_name + File_ext

###############################################################################
# URLs
###############################################################################

def Clean_URL(URL):
	"""Remove punctuation accidentally included after a URL"""
	# Check for closing parenthesis, because someone could write something like this:
	# “I like https://URL1 (it’s the same thing as https://URL2)
	while URL.endswith(")") and URL.count(")") > URL.count("("):
		URL = URL[:-1]
	# Check for other punctuation right after a URL
	URL = URL.rstrip(".,!?;:")
	return URL
