# -*- coding: utf-8 -*-

import sys
import yaml
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re

# Load the configuration file
Config_file = "Config.yaml"
try:
	with open(Config_file, "r") as File:
		# Config is a variable, so this file is named Config_manager.py
		Config = yaml.safe_load(File) or {}
except FileNotFoundError:
	print(f"[Config] Error: Configuration file “{Config_file}” doesn’t exist.")
	sys.exit(1)
except (OSError, ValueError, yaml.YAMLError) as Error:
	print(f"[Config] Error: Can’t load Configuration file “{Config_file}”: {Error}")
	sys.exit(1)
if not isinstance(Config, dict):
	print(f"[Config] Error: Configuration file “{Config_file}” must contain a YAML mapping.")
	sys.exit(1)
Config["Enabled_sections"] = {}

###############################################################################
# General: required sections
###############################################################################

Required = {
	"Discord": (
		"Bot_owner",
		"Token",
		"Bot_name",
	),
	"mysqlclient": (
		"host",
		"user",
		"password",
		"database",
	),
	"Localization": (
		"Default_language",
		"Available_languages",
	),
}

for Section, Keys in Required.items():
	if Section not in Config:
		print(f"[Config] Error: Section “{Section}” is missing.")
		sys.exit(1)
	for Key in Keys:
		if Key not in Config[Section] or Config[Section][Key] in (None, ""):
			print(f"[Config] Error: The section “{Section}” is present, but its key “{Key}” is missing or empty.")
			if Section == "Discord" and Key == "Token":
				print("See https://discordpy.readthedocs.io/en/stable/discord.html")
			sys.exit(1)

###############################################################################
# Localization
###############################################################################

# Select and load the localization file
Localization = Config["Localization"]
Localization_file = Localization.get("File")
Config_path = Path("Config.yaml").resolve()
if Localization_file not in (None, ""):
	if not isinstance(Localization_file, str):
		print("[Config] Error: “Localization.File” must be a YAML file path.")
		sys.exit(1)
	Localization_path = Path(Localization_file)
	if not Localization_path.is_absolute():
		Localization_path = Config_path.parent / Localization_path
	if Localization_path.suffix.lower() not in (".yaml", ".yml"):
		print("[Config] Error: “Localization.File” must point to a YAML file.")
		sys.exit(1)
else:
	Localization_path = Config_path.parent / "Localization.yaml"
try:
	with Localization_path.open("r", encoding="utf-8") as File:
		L10n = yaml.safe_load(File)
except FileNotFoundError:
	print(f"[Config] Error: Localization file “{Localization_path}” doesn’t exist.")
	sys.exit(1)
except (OSError, ValueError, yaml.YAMLError) as Error:
	print(f"[Config] Error: Can’t load localization file “{Localization_path}”: {Error}")
	sys.exit(1)
if not isinstance(L10n, dict):
	print(f"[Config] Error: Localization file “{Localization_path}” must contain a YAML mapping.")
	sys.exit(1)

# Validate available languages
Available_languages = Localization["Available_languages"]
if not isinstance(Available_languages, list) or not Available_languages:
	print("[Config] Error: “Localization.Available_languages” must be a non-empty YAML list.")
	sys.exit(1)
if len(Available_languages) != len(set(Available_languages)):
	print("[Config] Error: Duplicate languages in “Localization.Available_languages”.")
	sys.exit(1)
for Language in Available_languages:
	if not isinstance(Language, str) or not Language:
		print("[Config] Error: Every entry in “Localization.Available_languages” must be a non-empty string.")
		sys.exit(1)
if Localization["Default_language"] not in Available_languages:
	print("[Config] Error: “Localization.Default_language” must be one of the languages listed in “Localization.Available_languages”.")
	sys.exit(1)

###############################################################################
# Plugins
###############################################################################

Config["Enabled_sections"]["Plugins"] = False
if "Plugins" in Config:
	Plugins = Config["Plugins"]
	if not isinstance(Plugins, list) or not Plugins:
		print("[Config] Error: “Plugins” must be a non-empty YAML list.")
		sys.exit(1)
	Plugin_files_already_processed = set()
	for Index, Plugin in enumerate(Plugins):
		if not isinstance(Plugin, dict):
			print(f"[Config] Error: Entry {Index+1} of “Plugins” must be a YAML mapping.")
			sys.exit(1)
		Unknown_keys = set(Plugin) - {"File"}
		if Unknown_keys:
			print(f"[Config] Error: Unknown keys in “Plugins” entry {Index+1}: {Unknown_keys}.")
			sys.exit(1)
		if "File" not in Plugin or not isinstance(Plugin["File"], str) or not Plugin["File"].strip():
			print(f"[Config] Error: “File” is missing or invalid in “Plugins” entry {Index+1}. It must be a non-empty string.")
			sys.exit(1)
		Plugin_file = Plugin["File"]
		Plugin_path = Path(Plugin_file)
		if Plugin_path.is_absolute() or ".." in Plugin_path.parts:
			print(f"[Config] Error: “{Plugin_file}” in “Plugins” entry {Index+1} must be a relative Python file path without directory traversal.")
			sys.exit(1)
		if Plugin_path.suffix != ".py":
			print(f"[Config] Error: “{Plugin_file}” in “Plugins” entry {Index+1} must be a Python file.")
			sys.exit(1)
		if Plugin_file in Plugin_files_already_processed:
			print(f"[Config] Error: Duplicate plugin file “{Plugin_file}” in “Plugins”.")
			sys.exit(1)
		Plugin_files_already_processed.add(Plugin_file)
	# Flatten Config["Plugins"] into a list of strings
	Config["Plugins"] = [Plugin["File"] for Plugin in Plugins]
	Config["Enabled_sections"]["Plugins"] = True

###############################################################################
# Time zone & time format
###############################################################################

def Validate_time_zone(Scope, Time_zone):
	if Scope == "Local":
		Name = "Local_time_zone"
	else:
		Name = f"{Scope}.Time_zone"
	try:
		return ZoneInfo(Time_zone)
	except (TypeError, ValueError, ZoneInfoNotFoundError):
		print(f"[Config] Error: “{Name}” must be a valid time zone.")
		sys.exit(1)

def Validate_time_format(Scope, Time_format):
	if Scope == "Local":
		Name = "Local_time_format"
	else:
		Name = f"{Scope}.Time_format"
	if isinstance(Time_format, str) and Time_format:
		return Time_format
	else:
		print(f"[Config] Error: “{Name}” must be a non-empty string.")
		sys.exit(1)

Local_time_zone = Config.get("Local_time_zone")
if Local_time_zone in (None, ""):
	Config["Local_time_zone"] = ZoneInfo("UTC")
else:
	Config["Local_time_zone"] = Validate_time_zone("Local", Local_time_zone)

Local_time_format = Config.get("Local_time_format")
if Local_time_format in (None, ""):
	Config["Local_time_format"] = "%d/%m %H:%M"
else:
	Config["Local_time_format"] = Validate_time_format("Local", Local_time_format)

###############################################################################
# General: optional sections
###############################################################################

Optional = {
	"Mail": (
		"Server",
		"Bot_address",
	),
	"Users": (
		"Table",
	),
	"Polls": (
		"Table",
	),
}

for Section, Keys in Optional.items():
	Config["Enabled_sections"][Section] = False
	if Section not in Config:
		continue
	if Config[Section] is None:
		print(f"[Config] Error: Section “{Section}” is present but empty.")
		sys.exit(1)
	Config["Enabled_sections"][Section] = True
	for Key in Keys:
		if Key not in Config[Section] or Config[Section][Key] in (None, ""):
			print(f"[Config] Error: The section “{Section}” is present, but its key “{Key}” is missing or empty.")
			sys.exit(1)
	if Section == "Users":
		Birthday_messages = Config[Section].get("Birthday_messages")
		if Birthday_messages in (None, ""):
			Config["Users"]["Birthday_messages"] = False
		elif not isinstance(Birthday_messages, bool):
			print("[Config] Error: “Users.Birthday_messages” must be True or False.")
			sys.exit(1)

###############################################################################
# Functions for Discord servers
###############################################################################

def Validate_emojis_parameters(Emojis, Server_name):

	Validated_emojis = {}
	Command_names_already_processed = set()

	for Emoji, Infos_emoji in Emojis.items():

		if not isinstance(Emoji, str) or not Emoji.strip():
			print(f"[Config] Error: Every emoji in “{Server_name}.Reactions_counting.Emojis” must be a non-empty string.")
			sys.exit(1)
		# From the YAML config, an emoji without parameters is represented by None
		if Infos_emoji is None:
			Infos_emoji = {}
		if not isinstance(Infos_emoji, dict):
			print(f"[Config] Error: Configuration for emoji “{Emoji}” in “{Server_name}.Reactions_counting.Emojis” must be a YAML mapping.")
			sys.exit(1)
		Unknown_keys = set(Infos_emoji) - {
				"Command_name",
				"Action",
				"Only_moderators",
				"Only_owner"
		}
		if Unknown_keys:
			print(f"[Config] Error: Unknown keys for emoji “{Emoji}” in “{Server_name}.Reactions_counting.Emojis”: {Unknown_keys}.")
			sys.exit(1)

		if "Command_name" in Infos_emoji:
			Command_name = Infos_emoji["Command_name"]
			Is_command_name_valid = (
					isinstance(Command_name, str)
					and re.fullmatch(r"[\w-]{1,32}", Command_name, flags=re.UNICODE) is not None
					and Command_name == Command_name.lower()
			)
			if not Is_command_name_valid:
				print(f"[Config] Error: “Command_name” for emoji “{Emoji}” in “{Server_name}.Reactions_counting.Emojis” must be a valid Discord command name (1-32 lowercase letters, numbers, hyphens or underscores).")
				sys.exit(1)
			if Command_name in Command_names_already_processed:
				print(f"[Config] Error: Duplicate Command_name “{Command_name}” in “{Server_name}.Reactions_counting.Emojis”. Each emoji must have a unique command name.")
				sys.exit(1)
			Command_names_already_processed.add(Command_name)

		if "Action" not in Infos_emoji:
			Action = None
		else:
			Action = Infos_emoji["Action"]
			if not isinstance(Action, dict):
				print(f"[Config] Error: “Action” for emoji “{Emoji}” in “{Server_name}.Reactions_counting.Emojis” must be a YAML mapping.")
				sys.exit(1)
			Unknown_keys = set(Action) - {"Name", "Plugin"}
			if Unknown_keys:
				print(f"[Config] Error: Unknown keys in “Action” for emoji “{Emoji}” in “{Server_name}.Reactions_counting.Emojis”: {Unknown_keys}.")
				sys.exit(1)
			for Key in ("Name", "Plugin"):
				if Key not in Action or not isinstance(Action[Key], str) or not Action[Key].strip():
					print(f"[Config] Error: “Action.{Key}” for emoji “{Emoji}” in “{Server_name}.Reactions_counting.Emojis” is missing or invalid (must be a non-empty string).")
					sys.exit(1)

		if "Only_moderators" in Infos_emoji:
			if not isinstance(Infos_emoji["Only_moderators"], bool):
				print(f"[Config] Error: “Only_moderators” for emoji “{Emoji}” in “{Server_name}.Reactions_counting.Emojis” must be True or False.")
				sys.exit(1)
		if "Only_owner" in Infos_emoji:
			if not isinstance(Infos_emoji["Only_owner"], bool):
				print(f"[Config] Error: “Only_owner” for emoji “{Emoji}” in “{Server_name}.Reactions_counting.Emojis” must be True or False.")
				sys.exit(1)

		# Store validated parameters
		Validated_emojis[Emoji] = {
				"Command_name": Infos_emoji.get("Command_name"),
				"Action": Action,
				"Only_moderators": Infos_emoji.get("Only_moderators", False),
				"Only_owner": Infos_emoji.get("Only_owner", False)
		}

	return Validated_emojis

###############################################################################
# Specific configuration for Discord servers
###############################################################################

if not Config["Discord_servers"] or not isinstance(Config["Discord_servers"], list):
	print("[Config] Error: You must define as least one Discord server (as a YAML list)")
	sys.exit(1)
Server_names_already_processed = set()
Server_IDs_already_processed = set()

for Index, Server in enumerate(Config["Discord_servers"]):

	if not isinstance(Server, dict):
		print(f"[Config] Error: The entry {Index+1} of the section “Discord_servers” must be a YAML mapping.")
		sys.exit(1)
	if "Name" not in Server or Server["Name"] in (None, ""):
		print(f"[Config] Error: The entry {Index+1} of the section “Discord_servers” is missing required key “Name”.")
		sys.exit(1)
	Name = str(Server["Name"])
	if Name in Server_names_already_processed:
		print(f"[Config] Error: Duplicate server name “{Name}”.")
		sys.exit(1)
	Server_names_already_processed.add(Name)
	for Key in ("Discord_ID", ):
		if Key not in Server or Server[Key] in (None, ""):
			print(f"[Config] Error: “{Name}” is missing required key “{Key}”.")
			sys.exit(1)
	try:
		Server_ID = int(Server["Discord_ID"])
	except (TypeError, ValueError):
		print(f"[Config] Error: “{Name}.Discord_ID” must be a Discord server ID.")
		sys.exit(1)
	if Server_ID <= 0 or Server_ID in Server_IDs_already_processed:
		print(f"[Config] Error: Invalid or duplicate Discord server ID in “{Name}”.")
		sys.exit(1)
	Server["Discord_ID"] = Server_ID
	Server_IDs_already_processed.add(Server_ID)

	# Optional: default language for this Discord server
	Default_language = Server.get("Default_language")
	if Default_language in (None, ""):
		Server["Default_language"] = Config["Localization"]["Default_language"]
	elif Default_language not in Config["Localization"]["Available_languages"]:
		print(f"[Config] Error: “{Name}.Default_language” must be one of the languages listed in “Localization.Available_languages”.")
		sys.exit(1)

	# Optional: time zone and time format
	Time_zone = Server.get("Time_zone")
	if Time_zone in (None, ""):
		Server["Time_zone"] = Config["Local_time_zone"]
	else:
		Server["Time_zone"] = Validate_time_zone(Name, Time_zone)
	Time_format = Server.get("Time_format")
	if Time_format in (None, ""):
		Server["Time_format"] = Config["Local_time_format"]
	else:
		Server["Time_format"] = Validate_time_format(Name, Time_format)

	# Optional: logging chan
	Log_chan_ID = Server.get("Log_chan_ID")
	if Log_chan_ID in (None, ""):
		Server["Log_chan_ID"] = None
	else:
		try:
			Server["Log_chan_ID"] = int(Log_chan_ID)
		except (TypeError, ValueError):
			print(f"[Config] Error: “{Name}.Log_chan_ID” must be a valid Discord chan ID.")
			sys.exit(1)
		if Log_chan_ID <= 0:
			print(f"[Config] Error: “{Name}.Log_chan_ID” must be a valid Discord chan ID.")
			sys.exit(1)

	# Optional: history
	History = None
	if "History" in Server and isinstance(Server["History"], dict):
		History = Server["History"]
	if History:
		if "Enable" not in History or not isinstance(History["Enable"], bool):
			print(f"[Config] Error: “{Name}.History.Enable” is missing or invalid (must be True or False)).")
			sys.exit(1)
		if History["Enable"]:
			for Key in ("Chans_table", "Messages_table", "Storage_folder", "Storage_URL"):
				if Key not in History or History[Key] in (None, ""):
					print(f"[Config] Error: History is enabled for server “{Name}”, but key “{Key}” is missing or empty.")
					sys.exit(1)
	else:
		Server.setdefault("History", {})["Enable"] = False

	# Optional: reaction counting
	Reactions = None
	if "Reactions_counting" in Server and isinstance(Server["Reactions_counting"], dict):
		Reactions = Server["Reactions_counting"]
	if Reactions:
		if "Enable" not in Reactions or not isinstance(Reactions["Enable"], bool):
			print(f"[Config] Error: “{Name}.Reactions_counting.Enable” is missing or invalid (must be True or False).")
			sys.exit(1)
		if Reactions["Enable"]:
			for Key in ("Table", "Emojis"):
				if Key not in Reactions or Reactions[Key] in (None, ""):
					print(f"[Config] Error: Reaction counting is enabled for server “{Name}”, but key “{Key}” is missing or empty.")
					sys.exit(1)
			Starting_date = Reactions.get("Starting_date")
			if Starting_date in (None, ""):
				Reactions["Starting_date"] = None
			else:
				try:
					# str() because YAML loads an unquoted 2026-01-31 as a date object
					Starting_date = datetime.strptime(str(Starting_date), "%Y-%m-%d")
				except ValueError:
					print(f"[Config] Error: “{Name}.Reactions_counting.Starting_date” must be a valid date in YYYY-MM-DD format.")
					sys.exit(1)
				Reactions["Starting_date"] = Starting_date.replace(tzinfo=Server["Time_zone"])
			if not isinstance(Reactions["Emojis"], dict) or not Reactions["Emojis"]:
				print(f"[Config] Error: “{Name}.Reactions_counting.Emojis” must be a non-empty YAML mapping.")
				sys.exit(1)
			Reactions["Emojis"] = Validate_emojis_parameters(Reactions["Emojis"], Name)
			# When at least one plugin is enabled by an action handler
			if any(Infos_emoji["Action"] for Infos_emoji in Reactions["Emojis"].values()):
				# For the activation condition in Gears.Load_plugins()
				Config["Enabled_sections"]["Plugins"] = True

###############################################################################
# Build the Allowed_tables set
###############################################################################

Allowed_tables = set()

def Add_allowed_table(Table):
	if not isinstance(Table, str) or not Table.isidentifier():
		print(f"[Config] Error: Invalid SQL table name: {Table}")
		sys.exit(1)
	Allowed_tables.add(Table)

# Collect all configured database table names into the validator Allowed_tables
# Discord servers
for Server in Config["Discord_servers"]:
	# History
	if Server["History"]["Enable"]:
		Add_allowed_table(Server["History"]["Chans_table"])
		Add_allowed_table(Server["History"]["Messages_table"])
	# Reaction counting
	Reactions = Server.get("Reactions_counting")
	if Reactions and Reactions["Enable"]:
		Add_allowed_table(Reactions["Table"])
# Users
if Config["Enabled_sections"]["Users"]:
	Add_allowed_table(Config["Users"]["Table"])
# Polls
if Config["Enabled_sections"]["Polls"]:
	Add_allowed_table(Config["Polls"]["Table"])

###############################################################################
# IRC
###############################################################################

Config["Enabled_sections"]["IRC"] = False
if "IRC" in Config:
	Config["Enabled_sections"]["IRC"] = True
	# The keys "password" and "quit_message" are optional
	for Key in ("Bot_owner", "Server", "Nick", "Username", "Real_name"):
		if Key not in Config["IRC"] or Config["IRC"][Key] in (None, ""):
			print(f"[Config] Error: The section “IRC” is present, but its key “{Key}” is missing or empty.")
			sys.exit(1)

Config["Enabled_sections"]["IRC_bridges"] = False
if Config["Enabled_sections"]["IRC"]:
	if "IRC_bridges" in Config:
		Config["Enabled_sections"]["IRC_bridges"] = True
		for IRC_chan, Infos_Discord in Config["IRC_bridges"].items():
			if "Discord_ID" not in Infos_Discord or Infos_Discord["Discord_ID"] in (None, ""):
				print(f"[Config] Error: Key “Discord_ID” is missing or empty for “{IRC_chan}”.")
				sys.exit(1)
			# Modify from: IRC_chan = {Discord_ID: X, Webhook: Y}
			# 		   to: IRC_chan = {Discord_ID: X, Webhook: Y, IRC_chan: "IRC_chan"}
			Config["IRC_bridges"][IRC_chan]["IRC_chan"] = f"#{IRC_chan}"
	else:
		Config["IRC_bridges"] = {}
