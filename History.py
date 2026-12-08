# -*- coding: utf-8 -*-

import discord
from discord.ext import tasks
import datetime
from zoneinfo import ZoneInfo
import asyncio
import aiohttp
from urllib.parse import quote
import os
import re
import glob

from Config_manager import Config
import Gears
import DB_manager

Users_enabled = Config["Enabled_sections"]["Users"]
if Users_enabled:
	Users_table = Config["Users"]["Table"]
# Times stored in the DB are in UTC
UTC = datetime.timezone.utc
# Timezone used when interpreting user input or displaying dates
Timezone = ZoneInfo(Config["Server_timezone"])

###############################################################################
# Handling attachments
###############################################################################

async def Download_files(Table, Storage_folder, Files_to_download, Max_size, Check_images=False):
	# Wikimedia wants a User-Agent identifying the application
	Headers = {"User-Agent": "HarmoniaBot/0.1"}
	Downloaded_filenames = []
	Oversized_files = []
	if not os.path.exists(Storage_folder):
		try:
			os.makedirs(Storage_folder, exist_ok=True)
		except OSError as Error:
			print(f"[Discord_m] Error: Failed to create {Storage_folder}: {Error}")
			sys.exit(1)
	# Avoid unnecessary downloads when files cannot be saved
	if not os.access(Storage_folder, os.W_OK):
		print(f"[History] Error: No write permission in {Storage_folder}")
		sys.exit(1)
	async with aiohttp.ClientSession() as Session:
		for File_to_download in Files_to_download:
			try:
				async with Session.get(
						File_to_download["URL"],
						headers=Headers,
						allow_redirects=True
				) as Response:
					if Response.status != 200:
						print(f"[History] Warning: Response.status = {Response.status}")
						continue
					File_size = int(Response.headers.get("Content-Length", 0))
					# Max_size > 0 to check if a size limit is set
					# File_size > 0 in case the site doesn’t send the Content-Length header
					if Max_size > 0 and File_size > 0 and File_size > Max_size:
						Oversized_files.append(File_to_download["URL"])
						continue
					Destination_filename = File_to_download["Destination_filename"]
					File_path = os.path.join(Storage_folder, Destination_filename)
					with open(File_path, "wb") as File:
						File.write(await Response.read())
					if Check_images:
						Downloaded_filenames.append({
								"URL":			File_to_download["URL"],
								"Content_type":	Response.headers.get("Content-Type", "").lower(),
								"Filename":		Destination_filename
						})
					else:
						Downloaded_filenames.append(Destination_filename)
			except (aiohttp.ClientError, asyncio.TimeoutError) as Error:
				print(f"[History] Warning: Could not retrieve {File_to_download['URL']}: {Error}")
			except OSError as Error:
				print(
						"[History] Error: Could not save "
						f"{File_to_download['URL']} to {File_path}: {Error}"
				)
	if Oversized_files:
		print(f"[History] Warning: Oversized file\n{Oversized_files}")
	return Downloaded_filenames

def Determine_filenames(Table, Storage_folder, Date, Attachments):

	Assignments = []
	Assigned_base_names = {}

	# Group the attachments by the final base name that will be assigned to them.
	# This first pass is necessary because when someone sends a message by copy-pasting several
	# different images, Discord names them all image.png. Therefore they’re duplicates, even though
	# they haven’t been saved on disk yet.
	for Attachment in Attachments:
		Base_name, File_ext = os.path.splitext(Attachment.filename)
		Base_name = Gears.Normalize_filename(Base_name)
		Base_name = f"{Date}—{Base_name}"
		Key = (Base_name, File_ext)
		if Key not in Assigned_base_names:
			Assigned_base_names[Key] = []
		Assigned_base_names[Key].append(Attachment)

	for (Base_name, File_ext), Attachments_list in Assigned_base_names.items():
		Matching_files = set()
		Unnumbered_filename = None
		Existing_suffixes = []

		# Compare the filenames in this message with those already on disk
		File_pattern = os.path.join(Storage_folder, f"{Base_name}*{File_ext}")
		for Path in glob.glob(File_pattern):
			Matching_files.add(os.path.basename(Path))
		for Filename in Matching_files:
			Stem = os.path.splitext(Filename)[0]
			# Stem can have the format YYYYMMDD—Name_on_Discord[—Number]_DELETED.ext
			if Stem.endswith("_DELETED"):
				Stem = Stem.removesuffix("_DELETED")
			Parts = Stem.split("—")
			Prefix_is_date = (
					len(Parts) > 0
					and len(Parts[0]) == 8
					and Parts[0].isdigit()
			)
			# If an existing filename matches the format YYYYMMDD—Name_on_Discord.ext, it means that
			# it has been stored without duplicate so far, and therefore wasn’t numbered. Now it
			# must be renamed to add "—001" at the end, both on disk and in the DB.
			if len(Parts) == 2 and Prefix_is_date:
				Unnumbered_filename = Filename
			# If the filename matches YYYYMMDD—Name_on_Discord—Number.ext
			elif len(Parts) == 3 and Prefix_is_date and Parts[2].isdigit():
				Existing_suffixes.append(int(Parts[2]))

		Numbering_needed = (
				# Duplicates in the same message
				len(Attachments_list) > 1
				# Duplicates present on disk
				or Unnumbered_filename is not None
				or len(Existing_suffixes) > 0
		)
		if not Numbering_needed:
			Assignments.append(
				(Attachments_list[0], f"{Base_name}{File_ext}")
			)
			continue

		if Unnumbered_filename:
			Old_name = Unnumbered_filename
			Old_path = os.path.join(Storage_folder, Old_name)
			Stem = os.path.splitext(Old_name)[0]
			New_name = f"{Base_name}—001{File_ext}"
			# If the file was deleted but kept in storage, it still needs to be numbered
			if Stem.endswith("_DELETED"):
				New_name = f"{Base_name}—001_DELETED{File_ext}"
			New_path = os.path.join(Storage_folder, New_name)
			# Only rename if the file actually exists on disk
			if os.path.exists(Old_path):
				os.rename(Old_path, New_path)
			DB_manager.History_update_filename(Table, Old_name, New_name)
			Existing_suffixes.append(1)

		# Assign a unique number at the end of the base name of the current file, by determining the
		# biggest suffix that has already been assigned (even if one of the duplicate files has been
		# deleted from Discord and not kept in the storage folder).
		# The default value applies when Existing_suffixes remains empty (no duplicates on disk, but
		# two files with the same name uploaded in one message)
		Next_suffix = max(Existing_suffixes, default=0) + 1
		for Attachment in Attachments_list:
			Assignments.append(
				(
					Attachment,
					# Fixed-width numbering (00X format for files 1 to 9, then 0XX format)
					f"{Base_name}—{Next_suffix:03d}{File_ext}"
				)
			)
			Next_suffix += 1

	return Assignments

async def Download_from_Discord(Table, Storage_folder, Message):
	from Discord_manager import Register_destination_in_MPD
	Other_source_folder = os.path.join(Storage_folder, "other_sources")
	Date = Message.created_at.astimezone(Timezone).strftime("%Y%m%d")
	Attachments = []
	Downloaded_filenames = []
	# Determine the filename now to avoid duplicates, including when a message contains the same
	# filename multiple times
	Assignments = Determine_filenames(Table, Storage_folder, Date, Message.attachments)
	for Attachment, Destination_filename in Assignments:
		# When Discord changes the filename, duplicates (see the comment just below) can only be
		# handled in Discord_manager.py
		Register_destination_in_MPD(Attachment.id, Storage_folder, Destination_filename)

		# Check if the filename is already present in the other_sources folder, as it may have
		# been downloaded from another source than Discord. And if the attachments are images, the
		# version we receive from Discord has gone through their processing, which can recompress
		# images. Since the original is already on disk, there’s no point in keeping a version
		# potentially degraded by Discord.
		# Discord can change filenames, so those received from Discord won’t necessarily match the
		# original filenames. And since on_message() from Discord_manager.py brings us here at a
		# time when we have yet no trace of the original filename, that means the following check
		# will miss some files. Nevertheless, checking here will work for the majority of files, and
		# avoids writing them twice on disk.

		Other_source_file_path = os.path.join(Other_source_folder, Attachment.filename)
		# The file already exists → move it
		if os.path.exists(Other_source_file_path):
			Destination_path = os.path.join(Storage_folder, Destination_filename)
			try:
				os.replace(Other_source_file_path, Destination_path)
			except OSError as Error:
				print(
						"[History] Error: Could not move "
						f"{Other_source_file_path} to {Destination_path}: {Error}"
				)
			else:
				Downloaded_filenames.append(Destination_filename)
		# Otherwise → queue it for download
		else:
			Attachments.append({
					"URL": Attachment.url,
					"Destination_filename": Destination_filename
			})

	if len(Attachments) > 0:
		# A temporary list, because the same message may contain files with names changed or not by
		# Discord, and Downloaded_filenames can already contain filenames not changed.
		# Max_size = 0 because Discord sets its own limit on attachments’ size (today it’s 10 MB)
		Temp_list = await Download_files(Table, Storage_folder, Attachments, 0)
		Downloaded_filenames.extend(Temp_list)
	return Downloaded_filenames

def Delete_attachments(Keep, Storage_folder, Attachments):
	Deleted_filenames = []
	if not os.path.exists(Storage_folder):
		print("[History] Warning: The folder for the attachments isn’t accessible.")
		return
	# Deleting a single attachment → create a list with that single item
	if not isinstance(Attachments, list):
		Attachments = [Attachments]
	for Filename in Attachments:
		# File already deleted: don’t tag it twice, instead keep it as it is
		if Keep and "_DELETED" in Filename:
			Deleted_filenames.append(Filename)
			continue
		File_path = os.path.join(Storage_folder, Filename)
		if Keep:
			if os.path.exists(File_path):
				Base_name, File_ext = os.path.splitext(Filename)
				New_filename = f"{Base_name}_DELETED{File_ext}"
				New_file_path = os.path.join(Storage_folder, New_filename)
				os.rename(File_path, New_file_path)
			else:
				print(f"Warning: File {Filename} not found.")
				# To avoid losing all reference, keep the filename in the DB but mark it invalid
				New_filename = f"INVALID_{Filename}"
			Deleted_filenames.append(New_filename)
		else:
			try:
				os.remove(File_path)
			except OSError as Error:
				print(f"Warning: can’t delete file {Filename}: {Error}")
	return Deleted_filenames

###############################################################################
# Handling avatars
###############################################################################

async def Save_Discord_avatar(Discord_user, Discord_name, Storage_folder, Storage_URL, Users_table):
	Discord_ID = Discord_user.id
	Avatar = Discord_user.avatar
	# Only save custom avatars, not Discord’s default avatars
	if not Avatar:
		# When a user delete their avatar, reset the avatar_url field in the DB
		DB_manager.Users_update_avatar_URL(Users_table, Discord_ID, None)
		return
	Avatar_folder = os.path.join(Storage_folder, "avatars")
	try:
		os.makedirs(Avatar_folder, exist_ok=True)
		Extension = "gif" if Avatar.is_animated() else "png"
		Avatar_filename = f"Discord_{Discord_ID}_{Avatar.key}.{Extension}"
		Avatar_path = os.path.join(Avatar_folder, Avatar_filename)
		# Avoid downloading an avatar that is already stored
		if not os.path.exists(Avatar_path):
			Avatar_data = await Avatar.read()
			with open(Avatar_path, "wb") as File:
				File.write(Avatar_data)
		# Build the public URL of the saved avatar
		Avatar_URL = (
				Storage_URL.rstrip("/")
				+ "/avatars/"
				+ quote(Avatar_filename)
		)
		# Update the database if this Discord ID is registered
		DB_manager.Users_update_avatar_URL(Users_table, Discord_ID, Avatar_URL)
	except (discord.HTTPException, OSError) as Error:
		print(
				"[History] Warning: Could not save the avatar of "
				f"{Discord_name} ({Discord_ID}): {Error}"
		)

###############################################################################
# Handling messages
###############################################################################

async def Message_added(Table, Storage_folder, Author_name, Chan_ID, Message, Text, Relayed):
	# An UTC timestamp, used for the creation_date field, and for the index of the dictionary in the
	# content_history field.
	# The creation_date is redundant, but useful for efficient date comparisons in SQL, avoiding
	# JSON extraction. MariaDB DATETIME doesn’t support timezone offsets, so the time is in UTC
	# without timezone.
	# The creation_field cannot be automatically created by MariaDB, because the bot might be
	# retrieving old messages.
	Date = Message.created_at.astimezone(UTC).replace(tzinfo=None)
	Replied_message_ID = 0
	if Message.reference and Message.reference.resolved:
		Replied_message_ID = Message.reference.resolved.id
	if len(Message.attachments) > 0:
		Attachments_filenames = await Download_from_Discord(Table, Storage_folder, Message)
	else:
		Attachments_filenames = []
	DB_manager.History_addition(Table,
			Date,
			Chan_ID, Message.id, Replied_message_ID,
			Author_name, Text, Attachments_filenames, Relayed
	)

def Message_edited(Table, Storage_folder, Message_ID, Payload):

	Infos_message = DB_manager.History_fetch_message(Table, Message_ID)
	if not Infos_message:
		print("[History] Warning: this message can’t be edited in the DB, because it hasn’t been recorded in it.")
		return
	Keep = True
	if Users_enabled:
		Infos_user = {"Pseudo": Infos_message["User"]}
		User_ID = DB_manager.Users_check_presence(Users_table, Infos_user)
		if User_ID:
			Users = DB_manager.Users_fetch_users(Users_table)
			Infos_user = Users[User_ID]
			Keep = Infos_user["History_keep_all"]
	# Times stored in the DB are in UTC
	Date = datetime.datetime.now(UTC).replace(tzinfo=None)
	Content_history = Infos_message["Content_history"]

	# Find the most recent entry containing text
	Text_entries = []
	for Entry in Content_history:
		# Since History_addition() always creates the initial entry with a “Text” key, the
		# Text_entries variable should never be empty
		if "Text" in Content_history[Entry]:
			Text_entries.append(Entry)
	# The keys are ISO timestamps, so lexicographic order matches chronological order
	Date_last_text_edit = max(Text_entries)
	# Check if the text has changed
	Old_text = Content_history[Date_last_text_edit]["Text"]
	if "content" in Payload:
		New_text = Payload["content"]
	else:
		New_text = Old_text
	Text_changed = (Old_text != New_text)

	# Compare the attachments stored in the DB with the attachments currently reported by Discord
	Deleted_filenames = []
	Stored_filenames = Infos_message["Attachments"]
	if Stored_filenames:
		Discord_URLs = []
		Discord_filenames = []
		for Attachment in Payload.get("attachments", []):
			Discord_URLs.append(Attachment["url"])
			Discord_filenames.append(Attachment["filename"])
		for Stored_filename in Stored_filenames:

			# Attachments stored as URLs
			if Gears.Is_URL(Stored_filename):
				# Compare the original filename reported by Discord
				if Stored_filename in Discord_URLs:
					continue
				if Keep:
					# When the attachment is no longer present in the list reported by Discord, add
					# it as-is to Deleted_filenames, since URLs must not renamed
					Deleted_filenames.append(Stored_filename)
				continue

			# Attachments stored as files
			# The comparaison is on the filenames reported by Discord: revert the modifications made
			# when a filename is stored in the DB
			Original_filename = Gears.Retrieve_original_filename(Stored_filename)
			if Original_filename not in Discord_filenames:
				# Delete_attachments() returns a list, but in this case it processes only one file
				New_filename = Delete_attachments(Keep, Storage_folder, Stored_filename)[0]
				Deleted_filenames.append({
						"Old_filename": Stored_filename,
						"New_filename": New_filename,
				})

	# Ignore Discord automatic edits (resolving links, webhook normalization, etc)
	if not Text_changed and len(Deleted_filenames) == 0:
		return
	DB_manager.History_edition(Table, Keep, Message_ID, Date, New_text, Deleted_filenames)

def Message_deleted(Table, Storage_folder, Message_ID):
	Infos_message = DB_manager.History_fetch_message(Table, Message_ID)
	if not Infos_message:
		print("[History] Warning: this message can’t be deleted from the DB, because it hasn’t been recorded in it.")
		return
	# Ignore expired IRC messages that were automatically deleted from Discord
	if Infos_message["Expired"]:
		return
	# Times stored in the DB are in UTC
	Date = datetime.datetime.now(UTC).replace(tzinfo=None)
	Keep = True
	if Users_enabled:
		Infos_user = {"Pseudo": Infos_message["User"]}
		User_ID = DB_manager.Users_check_presence(Users_table, Infos_user)
		if User_ID:
			Users = DB_manager.Users_fetch_users(Users_table)
			Infos_user = Users[User_ID]
			Keep = Infos_user["History_keep_all"]
	Deleted_filenames = []
	Stored_filenames = Infos_message["Attachments"]
	if Stored_filenames:
		Deleted_filenames = Delete_attachments(Keep, Storage_folder, Stored_filenames)
	DB_manager.History_deletion(Table, Keep, Message_ID, Date, Deleted_filenames)
