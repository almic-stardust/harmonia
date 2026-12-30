# -*- coding: utf-8 -*-
# “DB” is susceptible to be a keyword used elsewhere → this file is named DB_manager.py

import sys
# This actually uses the package mysqlclient, a fork of MySQLdb adding Python 3 support
import MySQLdb
import MySQLdb.cursors
import json
import datetime

from Config_manager import Config

# By default, mysqlclient returns tuple cursors. But some functions benefit from the convenience
# provided by a dictionary: acess with Row["discord_id"] is easier to read than Row[0], and it
# doesn’t break when the columns are reordered in a SELECT. Therefore dictionary cursors are used
# everywhere in this module, because the advantage of consistency outweighs the small overhead.
def Connect_DB():
	try:
		Connection = MySQLdb.connect(
				**Config["mysqlclient"],
				cursorclass=MySQLdb.cursors.DictCursor,
		)
		return Connection
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)

###############################################################################
# Dates & times
###############################################################################

# With TIMESTAMP, MariaDB converts values from the connection’s session timezone to UTC when storing
# them, then converts them back to the session timezone when retrieving them.
# With DATETIME, MariaDB stores the date and time as supplied, it doesn’t automatically convert
# timezones. It’s the appropriate choice for timestamps that you manage explicitly as UTC.

# Times are stored in UTC in the DB, to avoid that changing a server’s timezone requires modifying
# existing records in the DB. Keep the UTC convention consistent throughout to the bot.
# - When inserting: remove timezone metadata, because DATETIME doesn’t store it.
#		Date = datetime.datetime.now(UTC).replace(tzinfo=None)
# - When retrieving: explicitly restore the UTC timezone metadata.
#		Date = Date.replace(tzinfo=UTC)
# - When displaying: use .astimezone() to convert to the desired timezone.

UTC = datetime.timezone.utc

# Convert an aware datetime to a naive UTC datetime for a MariaDB DATETIME column
def From_TZ_to_naive(Date):
	if Date.tzinfo is None or Date.utcoffset() is None:
		raise ValueError("Naive datetime objects are rejected, they must have a tzinfo attribute.")
	Date = Date.astimezone(UTC).replace(tzinfo=None)
	return Date

# Interpret a MariaDB DATETIME value as UTC and return an aware datetime
def From_naive_to_UTC_TZ(Date):
	if Date is None:
		return None
	if Date.tzinfo is None or Date.utcoffset() is None:
		Date = Date.replace(tzinfo=UTC)
	else:
		Date = Date.astimezone(UTC)
	return Date

# Parse an ISO timestamp and normalize it to aware UTC
def From_ISO_to_UTC_TZ(Date):
	Date = datetime.datetime.fromisoformat(Date)
	Date = From_naive_to_UTC_TZ(Date)
	return Date

###############################################################################
# History
###############################################################################

def History_update_filename(Table, Old_filename, New_filename):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		# Validate table name before incorporating it into an SQL query
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		# Check if there is an entry with Old_filename in its content_history field
		Cursor.execute(f"""
				SELECT message_id, content_history FROM {Table}
				WHERE JSON_SEARCH(content_history, 'one', %s) IS NOT NULL """,
				# For Cursor.execute(Query, Values) the second argument must be a sequence of
				# parameters, even if there is only one value. In some functions, parameters must be
				# added conditionally, a tuple won’t work in those case, so use a list everywhere
				# for consistency.
				[Old_filename]
		)
		Result = Cursor.fetchone()
		if not Result:
			print("[DB] Error: There’s already a file with that name in the folder, but it wasn’t registered in the DB for that message")
			return
		Message_ID = Result["message_id"]
		Content_history = json.loads(Result["content_history"])
		Modified = False
		for Entry in Content_history:
			# Local import, to avoid adding a dependency on the Gears module (and therefore on
			# Discord_manager and History too) for display_history
			from Gears import Is_URL
			if "Attachments" in Content_history[Entry]:
				for Index, Filename in enumerate(Content_history[Entry]["Attachments"]):
					if Is_URL(Filename):
						continue
					if Filename == Old_filename:
						Content_history[Entry]["Attachments"][Index] = New_filename
						Modified = True
			if "Deleted_attachments" in Content_history[Entry]:
				for Index, Filename in enumerate(Content_history[Entry]["Deleted_attachments"]):
					if Is_URL(Filename):
						continue
					if Filename == Old_filename:
						Content_history[Entry]["Deleted_attachments"][Index] = New_filename
						Modified = True
		if not Modified:
			print("[DB] Error: filename found by JSON_SEARCH(), but no matching list entry was updated.")
			return
		Cursor.execute(f"""
				UPDATE {Table} SET content_history = %s
				WHERE message_id = %s""",
				[json.dumps(Content_history), Message_ID]
		)
		# Autocommit could leave the DB in a partially updated state: a batch of related updates
		# could be only partially applied, because one of them raised an exception. Therefore, it’s
		# preferable to commit every time
		Connection.commit()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def History_addition(Table, Date, Chan_ID, Message_ID, Replied_message_ID, Discord_username, Text, Attachments, Relayed):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		# Retrieve the necessary informations from the DB
		Cursor.execute(f"""
				SELECT message_id FROM {Table}
				WHERE message_id = %s""",
				[Message_ID]
		)
		Result = Cursor.fetchone()
		if Result:
			print("[DB] Warning: this message was already stored in the DB.")
			return
		Date = From_TZ_to_naive(Date)
		# Truncate the milliseconds representation to hundredths of a second (HH:MM:SS.xx)
		New_entry = Date.isoformat(timespec="milliseconds")[:-1]
		Content_history = {New_entry: {
				"Text": Text
		}}
		if len(Attachments) > 0:
			Content_history[New_entry]["Attachments"] = Attachments
		Content_history = json.dumps(Content_history)
		# The creation_date is redundant, but useful for efficient date comparisons in SQL, avoiding
		# JSON extraction
		Cursor.execute(f"""
				INSERT INTO {Table} (
					creation_date,
					chan_id, message_id, reply_to,
					user, content_history, relayed)
				VALUES (%s, %s, %s, %s, %s, %s, %s)""",
				[
					Date,
					Chan_ID, Message_ID, Replied_message_ID,
					Discord_username, Content_history, Relayed
				]
		)
		Connection.commit()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def History_edition(Table, Keep, Message_ID, Date, New_text, Deleted_filenames):

	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		# Retrieve the necessary informations from the DB
		Cursor.execute(f"""
				SELECT content_history FROM {Table}
				WHERE message_id = %s""",
				[Message_ID]
		)
		Result = Cursor.fetchone()
		if not Result:
			print(f"[DB] Warning: this message can’t be edited in the DB, because it hasn’t been recorded in it.")
			return

		Content_history = json.loads(Result["content_history"])
		# The keys are ISO timestamps, so lexicographic order matches chronological order
		First_entry = min(Content_history)
		if Keep:
			Date = From_TZ_to_naive(Date)
			# Truncate the milliseconds representation to hundredths of a second (HH:MM:SS.xx)
			Current_entry = Date.isoformat(timespec="milliseconds")[:-1]
			# Find the latest text
			Latest_text = None
			Last_text_entry = None
			for Entry in Content_history:
				if "Text" in Content_history[Entry]:
					if Last_text_entry is None or Last_text_entry < Entry:
						Last_text_entry = Entry
			if Last_text_entry is not None:
				Latest_text = Content_history[Last_text_entry]["Text"]
			Content_history[Current_entry] = {}
			# An edit might be an image’s deletion, therefore only create a text entry if necessary
			if Latest_text != New_text:
				Content_history[Current_entry]["Text"] = New_text
		else:
			if New_text:
				Content_history[First_entry]["Text"] = New_text
			else:
				Content_history[First_entry].pop("Text", None)
			# If Keep was previously set to True and was subsequently changed to False, remove all
			# potential editions. The use of list() is necessary, because it isn’t possible to
			# safely remove entries from a dictionary while iterating directly over it.
			for Entry in list(Content_history):
				if Entry > First_entry:
					del Content_history[Entry]

		if len(Deleted_filenames) > 0:
			if Keep:
				Content_history[Current_entry]["Deleted_attachments"] = []
			for Deleted_filename in Deleted_filenames:
				# Once a message has been posted, Discord doesn’t allow attachments to be added
				First_entry_attachments = Content_history[First_entry].get("Attachments", [])
				if Deleted_filename["Old_filename"] in First_entry_attachments:
					First_entry_attachments.remove(Deleted_filename["Old_filename"])
					if len(First_entry_attachments) == 0:
						del Content_history[First_entry]["Attachments"]
				if Keep:
					Content_history[Current_entry]["Deleted_attachments"].append(
							Deleted_filename["New_filename"]
					)

		Content_history = json.dumps(Content_history)
		Query = f"UPDATE {Table} SET content_history = %s WHERE message_id = %s"
		Values = [Content_history, Message_ID]
		Cursor.execute(Query, Values)
		Connection.commit()

	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def History_deletion(Table, Keep, Message_ID, Date, Deleted_attachments):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		# Retrieve the necessary informations from the DB
		Cursor.execute(f"""
				SELECT content_history FROM {Table}
				WHERE message_id = %s""",
				[Message_ID]
		)
		Result = Cursor.fetchone()
		if not Result:
			print(f"[DB] Warning: this message can’t be deleted from the DB, because it hasn’t been recorded in it.")
			return
		Content_history = json.loads(Result["content_history"])
		# The keys are ISO timestamps, so lexicographic order matches chronological order
		Current_entry = max(Content_history)
		if Keep:
			Date = From_TZ_to_naive(Date)
			Query = f"UPDATE {Table} SET deletion_date = %s"
			Values = [Date]
			if len(Deleted_attachments) > 0:
				# if Deleted_attachments isn’t empty, it means Content_history[Current_entry] had an
				# "Attachements" entry, with files that have just been marked as deleted
				if "Attachments" in Content_history[Current_entry]:
					del Content_history[Current_entry]["Attachments"]
				# The message might have been edited to delete some attachments but not all, so the
				# latest edition could already contain a "Deleted_attachments" entry
				if "Deleted_attachments" in Content_history[Current_entry]:
					Content_history[Current_entry]["Deleted_attachments"].extend(
							Deleted_attachments
					)
				else:
					Content_history[Current_entry]["Deleted_attachments"] = list(
							Deleted_attachments
					)
				Content_history = json.dumps(Content_history)
				Query += ", content_history = %s"
				Values.append(Content_history)
			Query += " WHERE message_id = %s"
			Values.append(Message_ID)
		else:
			Query = f"DELETE FROM {Table} WHERE message_id = %s"
			Values = [Message_ID]
		Cursor.execute(Query, Values)
		Connection.commit()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def History_fetch_message(Table, Message_ID):

	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				SELECT
					creation_date,
					chan_id,
					message_id,
					reply_to,
					user,
					content_history,
					reactions,
					relayed,
					expired,
					deletion_date
				FROM {Table} WHERE message_id = %s""",
				[Message_ID]
		)
		Result = Cursor.fetchone()

		Infos_message = None
		Content_history = {}
		Attachments = []
		Deleted_attachments = []

		if Result:

			if Result["content_history"]:
				Content_history = Result["content_history"]
				# Decode the JSON only if the returned object is a string: depending on the driver
				# version, MariaDB may return JSON columns as already-decoded Python objects
				if isinstance(Content_history, str):
					try:
						Content_history = json.loads(Content_history)
					except json.JSONDecodeError:
						print("[DB] Invalid data in content_history:", repr(Content_history))
						Content_history = {}
				if isinstance(Content_history, dict) and Content_history:
					Converted_entry = {}
					for Date, Text in Content_history.items():
						UTC_date = From_ISO_to_UTC_TZ(Date)
						Converted_entry[UTC_date] = Text
					Content_history = Converted_entry
					First_entry = min(Content_history)
					Attachments = Content_history[First_entry].get("Attachments", [])
					for Entry in Content_history.values():
						if "Deleted_attachments" in Entry:
							Deleted_attachments.append(Entry["Deleted_attachments"])

			if Result["reactions"]:
				Reactions = Result["reactions"]
				if isinstance(Reactions, str):
					Reactions = json.loads(Reactions)
			else:
				Reactions = {}

			Infos_message = {
					"Creation_date":		From_naive_to_UTC_TZ(Result["creation_date"]),
					"Chan_ID":				Result["chan_id"],
					"Message_ID":			Result["message_id"],
					"Reply_to":				Result["reply_to"] if Result["reply_to"] else None,
					"User":					Result["user"],
					"Content_history":		Content_history,
					"Attachments":			Attachments,
					"Deleted_attachments":	Deleted_attachments,
					"Reactions":			Reactions,
					"Relayed":				bool(Result["relayed"]),
					"Expired":				bool(Result["expired"]),
					"Deletion_date":		From_naive_to_UTC_TZ(Result["deletion_date"]),
			}

		return Infos_message

	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

###############################################################################
# Display history
###############################################################################

def Register_Discord_chan(Table, ID, Position, Name):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				INSERT INTO {Table} (id, position, name)
				VALUES (%s, %s, %s)
				ON DUPLICATE KEY UPDATE
					position = VALUES(position),
					name = VALUES(name)""",
				[ID, Position, Name]
		)
		Connection.commit()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Delete_Discord_chan(Table, ID):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				DELETE FROM {Table}
				WHERE id = %s""",
				[ID]
		)
		Connection.commit()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Get_registered_Discord_chans(Table):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				SELECT id, position, name FROM {Table}
				ORDER BY position"""
		)
		Chans = {}
		for Row in Cursor.fetchall():
			Chan_ID = int(Row["id"])
			Chans[Chan_ID] = [Row["position"], Row["name"]]
		return Chans
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def History_messages_to_display(Table, Chan_ID, Before=None, Limit=50):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Query = f"""
			SELECT
				creation_date,
				message_id,
				reply_to,
				user,
				content_history,
				reactions,
				expired,
				deletion_date
			FROM {Table}
			WHERE chan_id = %s"""
		Values = [Chan_ID]
		if Before is not None:
			Date = From_ISO_to_UTC_TZ(Before)
			Date = From_TZ_to_naive(Date)
			Query += " AND creation_date < %s"
			Values.append(Date)
		Query += " ORDER BY creation_date DESC LIMIT %s"
		Values.append(Limit)
		Cursor.execute(Query, Values)
		Result = Cursor.fetchall()
		# Modify the rows in place, to avoid building a new dictionary
		for Row in Result:
			Row["creation_date"] = From_naive_to_UTC_TZ(Row["creation_date"])
			Row["deletion_date"] = From_naive_to_UTC_TZ(Row["deletion_date"])
		# fetchall() returns a tuple, and the caller uses reverse()
		return list(Result)
	except MySQLdb.Error as error:
		print(f"[DB] Error: {error}")
		raise
	finally:
		Cursor.close()
		Connection.close()

###############################################################################
# Reactions
###############################################################################

def Reactions_addition(Table, Date, Chan_ID, Message_ID, Emoji, Count):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Date = From_TZ_to_naive(Date)
		Cursor.execute(f"""
				INSERT INTO {Table}
				(date, chan_id, message_id, emoji, count)
				VALUES (%s, %s, %s, %s, %s)
				ON DUPLICATE KEY UPDATE count = count + VALUES(count)""",
				(Date, Chan_ID, Message_ID, Emoji, Count)
		)
		Connection.commit()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Reactions_deletion(Table, Chan_ID, Message_ID, Emoji):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				UPDATE {Table} SET count = count - 1
				WHERE chan_id = %s AND message_id = %s AND emoji = %s AND count > 0""",
				[Chan_ID, Message_ID, Emoji]
		)
		Reaction_is_present = Cursor.rowcount > 0
		if Reaction_is_present:
			Cursor.execute(f"""
					DELETE FROM {Table}
					WHERE chan_id = %s AND message_id = %s AND emoji = %s AND count <= 0""",
					(Chan_ID, Message_ID, Emoji)
			)
		Connection.commit()
		return Reaction_is_present
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Reactions_clear(Table, Chan_ID, Message_ID, Emoji=None):
	if not Table.isidentifier():
		raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if Emoji is None:
			Cursor.execute(f"""
					DELETE FROM {Table}
					WHERE chan_id = %s AND message_id = %s""",
					[Chan_ID, Message_ID]
			)
		else:
			Cursor.execute(f"""
					DELETE FROM {Table}
					WHERE chan_id = %s AND message_id = %s AND emoji = %s""",
					(Chan_ID, Message_ID, Emoji)
			)
		Connection.commit()
	finally:
		Cursor.close()
		Connection.close()

def Reactions_fetch(Table, Chan_ID, Message_ID):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				SELECT emoji, count FROM {Table}
				WHERE chan_id = %s AND message_id = %s""",
				[Chan_ID, Message_ID]
		)
		return Cursor.fetchall()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Reactions_get_total(Table, Emoji):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				SELECT SUM(count) AS total FROM {Table}
				WHERE emoji = %s""",
				[Emoji]
		)
		Result = Cursor.fetchone()
		Total = 0
		if Result and Result["total"] is not None:
			Total = Result["total"]
		return Total
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Reactions_get_list(Table, Emoji, Limit=None):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		# If Limit is provided, fetch only that many records, else fetch all
		if Limit:
			Cursor.execute(f"""
					SELECT date, chan_id, message_id, count FROM {Table}
					WHERE emoji = %s ORDER BY id DESC LIMIT %s""",
					[Emoji, Limit]
			)
		else:
			Cursor.execute(f"""
					SELECT date, chan_id, message_id, count FROM {Table}
					WHERE emoji = %s ORDER BY id DESC""",
					[Emoji]
			)
		Result = Cursor.fetchall()
		# Modify the rows in place, to avoid building a new dictionary
		for Row in Result:
			Row["date"] = From_naive_to_UTC_TZ(Row["date"])
		return Result
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

###############################################################################
# IRC
###############################################################################

def Messages_potentially_expired(Table):
	"""Returns messages corresponding to the period ranging from 1 to 13 months (13 months = one
	year, plus a safety margin)."""
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				SELECT creation_date, chan_id, message_id, user FROM {Table}
				WHERE relayed = TRUE
				AND expired = FALSE
				AND creation_date BETWEEN UTC_TIMESTAMP() - INTERVAL 13 MONTH
						AND UTC_TIMESTAMP() - INTERVAL 1 MONTH"""
		)
		Result = Cursor.fetchall()
		# Modify the rows in place, to avoid building a new dictionary
		for Row in Result:
			Row["creation_date"] = From_naive_to_UTC_TZ(Row["creation_date"])
		return Result
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Mark_message_expired(Table, Chan_ID, Message_ID):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				UPDATE {Table} SET expired = TRUE
				WHERE chan_id = %s AND message_id = %s""",
				[Chan_ID, Message_ID]
		)
		Connection.commit()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

###############################################################################
# Users
###############################################################################

def Users_check_presence(Table, Infos_user):
	"""Check if the identifiers of this user (pseudo, first name, last name, etc) match other
	identifiers already present in the DB."""

	Connection = Connect_DB()
	Cursor = Connection.cursor()
	Fields = {
			"pseudo": "",
			"mail": "",
			"first_name": "",
			"last_name": "",
			"ml_pseudo": "",
			"wiki_pseudo": "",
			"irc_pseudo": "",
			"forum_pseudo": "",
			"discord_username": "",
			"pseudo_displayed_on_discord": "",
	}
	Dict_keys = {
		"Pseudo", "Mail", "First_name", "Last_name",
		"ML_pseudo", "Wiki_pseudo", "IRC_pseudo", "Forum_pseudo",
		"Discord_username", "Discord_display_name"
	}
	for Dict_key in Dict_keys:
		if Dict_key in Infos_user:
			Fields[Dict_key.lower()] = Infos_user[Dict_key]

	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Other_identifiers = {}
		for Column in Fields:
			if not Fields[Column]:
				continue
			for Other_column in Fields:
				Cursor.execute(f"""
						SELECT * FROM {Table}
						WHERE {Other_column} = %s""",
						[Fields[Column]]
				)
				Results = Cursor.fetchall()
				if len(Results) > 0:
					for Result in Results:
						# In theory the email field can’t be null, but belt and braces
						if Result.get("mail"):
							Mail_login = Result["mail"].split("@")[0]
							Mail_login = Mail_login.split("+")[0]
							# Sometimes used as an alternative recipient delimiter
							Mail_login = Mail_login.split("-")[0]
						else:
							Mail_login = None
						User_ID = Result["id"]
						Other_identifiers[User_ID] = {
								"Mail":						Result["mail"],
								"First_name":				Result["first_name"],
								"Last_name":				Result["last_name"],
								"Pseudos": {
										"Main":				Result["pseudo"],
										"Mail_login":		Mail_login,
										"ML":				Result["ml_pseudo"],
										"Wiki":				Result["wiki_pseudo"],
										"IRC":				Result["irc_pseudo"],
										"Forum":			Result["forum_pseudo"],
										"Discord_username":	Result["discord_username"],
										"Pseudo_displayed_on_Discord": Result["pseudo_displayed_on_discord"],
								}
						}

		if len(Other_identifiers) > 0:
			for Candidate_ID in Other_identifiers:
				Infos_candidate = Other_identifiers[Candidate_ID]
				Old_pseudo = Infos_candidate["Pseudos"]["Main"]
				New_pseudo = Infos_user.get("Pseudo")
				Same_name = (
						# Prevent a candidate with no registered first or last name from being
						# identified as the same user as another one who also lacks these fields. If
						# both users lack a given field, the comparison is true cause None == None
						Infos_user.get("First_name") and Infos_user.get("Last_name")
						and Infos_candidate.get("First_name") == Infos_user["First_name"]
						and Infos_candidate.get("Last_name") == Infos_user["Last_name"]
				)
				Same_mail = (
						# Prevent a candidate with no registered mail adresse from being identified
						# as the same user as another one who also lacks this field
						Infos_user.get("Mail")
						and Infos_candidate.get("Mail") == Infos_user["Mail"]
				)
				if Same_name or Same_mail:
					if New_pseudo and New_pseudo != Old_pseudo:
						print(f"[DB] New pseudo? “{Old_pseudo}” vs new “{New_pseudo}”")
					return Candidate_ID

				# Check if there’s a match in the pseudos of the different platforms
				Candidate_values = set()
				for Value in Infos_candidate["Pseudos"].values():
					if Value:
						Candidate_values.add(Value.strip().lower())
				User_values = set()
				for Key in ("Pseudo", "ML_pseudo", "Wiki_pseudo", "IRC_pseudo", "Forum_pseudo", "Discord_username", "Pseudo_displayed_on_Discord"):
					Value = Infos_user.get(Key)
					if Value:
						User_values.add(Value.strip().lower())
				for Value in User_values:
					if Value in Candidate_values:
						if New_pseudo and New_pseudo != Old_pseudo:
							print(f"[DB] New pseudo? “{Old_pseudo}” vs “{New_pseudo}”")
						return Candidate_ID

		# If we haven’t found anything
		return None

	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Users_fetch_users(Table):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	Users = {}
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"SELECT * FROM {Table}")
		Results = Cursor.fetchall()
		for Result in Results:
			User_ID = Result["id"]
			Keep = Result["history_keep_all"]
			if Keep is None:
				Keep = True
			else:
				Keep = bool(Keep)
			Dates = json.loads(Result["renewals"]) if Result["renewals"] else {}
			Renewals = {}
			for Year, Dates_for_year in Dates.items():
				Year = int(Year)
				Renewals[Year] = []
				for Date in Dates_for_year:
					# Times are stored in UTC in the DB
					Renewals[Year].append(From_ISO_to_UTC_TZ(Date))
				Renewals[Year].sort()
			Amounts = json.loads(Result["contributions"]) if Result["contributions"] else {}
			Contributions = {}
			if len(Amounts) > 0:
				for Year, Amount in Amounts.items():
					Contributions[int(Year)] = Amount
			Infos_user = {
					"Pseudo":						Result["pseudo"],
					"ID":							User_ID,
					"Mail":							Result["mail"],
					"First_name":					Result["first_name"],
					"Last_name":					Result["last_name"],
					"Birthday":						Result["birthday"],
					"Language":						Result["language"],
					"ML_pseudo":					Result["ml_pseudo"],
					"Wiki_pseudo":					Result["wiki_pseudo"],
					"IRC_pseudo":					Result["irc_pseudo"],
					"Forum_pseudo":					Result["forum_pseudo"],
					"Discord_username":				Result["discord_username"],
					"Discord_ID":					Result["discord_id"],
					"Pseudo_displayed_on_Discord":	Result["pseudo_displayed_on_discord"],
					"Discord_expiration_for_IRC":	Result["discord_expiration_for_irc"],
					"History_keep_all":				Keep,
					"Avatar_URL":					Result["avatar_url"],
					"Renewals":						Renewals,
					"Contributions":				Contributions,
					"Last_medium":					Result["last_medium"],
			}
			Users[User_ID] = Infos_user
		return Users
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Users_manage_user(Table, Action, Infos_user):
	"""This function expects a complete and clean dictionary as input. All necessary checks are
	assumed to have been performed."""

	if Action not in ("Add", "Update"):
		raise ValueError(f"[DB] Error: Users_manage_user() received an invalid action “{Action}”")
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	if "Language" not in Infos_user:
		Infos_user["Language"] = Config["Localization"]["Default_language"]
	Contributions = json.dumps(Infos_user["Contributions"]) if Infos_user["Contributions"] else None

	Birthday = Infos_user.get("Birthday")
	if Birthday in (None, ""):
		Birthday = None
	# datetime.datetime is a subclass of datetime.date, so this check must be performed first
	elif isinstance(Birthday, datetime.datetime):
		raise ValueError("Birthday must be a date, not a datetime.")
	elif not isinstance(Birthday, datetime.date):
		try:
			Birthday = datetime.date.fromisoformat(Birthday)
		except (TypeError, ValueError):
			# “from None” because the traceback needs to show only this new error, not the one that 
			# triggered it, since this error message says all there is to know
			raise ValueError("Birthday must be a valid date in YYYY-MM-DD format.") from None

	# Normalize and sort renewal dates, to ensure the format of the renewals field
	Renewals = {}
	for Year, Dates in Infos_user["Renewals"].items():
		Year = int(Year)
		if Year not in Renewals:
			Renewals[Year] = set()
		for Date in Dates:
			# Necessary for deduplication and sorting:
			# - a naive datetime is not equal to an aware one
			# - in order to use sorted() on a set of datetimes, it must contain only one type,
			#   either naive or offset-aware
			Date = From_naive_to_UTC_TZ(Date)
			Renewals[Year].add(Date)
	Formatted_renewals = {}
	for Year, Dates in sorted(Renewals.items()):
		Formatted_dates = []
		# Sort while they’re still dates, then turn each into a SQL-compatible string
		Dates = sorted(Dates)
		for Date in Dates:
			Date = From_TZ_to_naive(Date)
			Formatted_dates.append(Date.strftime("%Y-%m-%d %H:%M:%S"))
		Formatted_renewals[Year] = Formatted_dates
	Renewals = json.dumps(Formatted_renewals, sort_keys=True)

	if Action == "Add":
		Query = f"""
				INSERT INTO {Table} (
					pseudo,
					mail,
					first_name,
					last_name,
					birthday,
					language,
					ml_pseudo,
					wiki_pseudo,
					irc_pseudo,
					forum_pseudo,
					discord_username,
					discord_id,
					pseudo_displayed_on_discord,
					discord_expiration_for_irc,
					history_keep_all,
					avatar_url,
					renewals,
					contributions,
					last_medium)
				VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""
	if Action == "Update":
		User_ID = Infos_user["ID"]
		Query = f"""
				UPDATE {Table} SET
					pseudo = %s,
					mail = %s,
					first_name = %s,
					last_name = %s,
					birthday = %s,
					language = %s,
					ml_pseudo = %s,
					wiki_pseudo = %s,
					irc_pseudo = %s,
					forum_pseudo = %s,
					discord_username = %s,
					discord_id = %s,
					pseudo_displayed_on_discord = %s,
					discord_expiration_for_irc = %s,
					history_keep_all = %s,
					avatar_url = %s,
					renewals = %s,
					contributions = %s,
					last_medium = %s
				WHERE id = %s"""

	# Avoid directly inserting JSON into a SQL query, since it could break if the JSON contains
	# quotes. Using %s instead, in combination with this Values list, allows mysqlclient to escape
	# JSON strings, thus avoiding the risk of SQL syntax errors
	Values = [
			Infos_user["Pseudo"],
			Infos_user["Mail"],
			Infos_user["First_name"],
			Infos_user["Last_name"],
			Birthday,
			Infos_user["Language"],
			Infos_user["ML_pseudo"],
			Infos_user["Wiki_pseudo"],
			Infos_user["IRC_pseudo"],
			Infos_user["Forum_pseudo"],
			Infos_user["Discord_username"],
			Infos_user["Discord_ID"],
			Infos_user["Pseudo_displayed_on_Discord"],
			Infos_user["Discord_expiration_for_IRC"],
			Infos_user["History_keep_all"],
			Infos_user["Avatar_URL"],
			Renewals,
			Contributions,
			Infos_user["Last_medium"]
	]
	if Action == "Update":
		Values.append(User_ID)

	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(Query, Values)
		Connection.commit()
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Users_update_avatar_URL(Table, Discord_ID, Avatar_URL):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(
				f"SELECT id FROM {Table} WHERE discord_id = %s",
				[Discord_ID]
		)
		if not Cursor.fetchone():
			return False
		Cursor.execute(
				f"UPDATE {Table} SET avatar_url = %s WHERE discord_id = %s",
				[Avatar_URL, Discord_ID]
		)
		Connection.commit()
		return True
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Users_fetch_birthdays(Table, Month, Day):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				SELECT discord_id FROM {Table}
				WHERE MONTH(birthday) = %s
				AND DAY(birthday) = %s
				AND discord_id IS NOT NULL""",
				[Month, Day]
		)
		# Build and return a list of Discord ID
		Birthdays = []
		for Row in Cursor.fetchall():
			Birthdays.append(Row["discord_id"])
		return Birthdays
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

###############################################################################
# Polls
###############################################################################

def Polls_create(Table, User, Question, Choices):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				INSERT INTO {Table} (user, question, choices)
				VALUES (%s, %s, %s)""",
				[User, Question, json.dumps(Choices)]
		)
		Connection.commit()
		return Cursor.lastrowid
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Polls_close(Table, Poll_ID):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				UPDATE {Table} SET active = FALSE
				WHERE id = %s""",
				[Poll_ID]
		)
		if Cursor.rowcount == 0:
			return False
		Connection.commit()
		return True
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Polls_delete(Table, Poll_ID):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				DELETE FROM {Table}
				WHERE id = %s""",
				[Poll_ID]
		)
		if Cursor.rowcount == 0:
			return False
		Connection.commit()
		return True
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Polls_fetch(Table, Poll_ID):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Cursor.execute(f"""
				SELECT * FROM {Table}
				WHERE id = %s""",
				[Poll_ID]
		)
		Result = Cursor.fetchone()
		if not Result:
			return None
		Choices = json.loads(Result["choices"]) if Result["choices"] else {}
		if Choices:
			Temp = {}
			for Index, Choice in enumerate(Choices):
				Temp[Index + 1] = Choice
			Choices = Temp
		Infos_poll = {
				"ID":				Poll_ID,
				"Creation_date":	From_naive_to_UTC_TZ(Result["creation_date"]),
				"Author":			Result["user"] if Result["user"] else "Anonymous",
				"Question":			Result["question"],
				"Choices":			Choices,
				"Votes":			json.loads(Result["votes"]) if Result["votes"] else {},
				"Proxies":			json.loads(Result["proxies"]) if Result["proxies"] else {},
				"Active":			bool(Result["active"]),
		}
		return Infos_poll
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Polls_fetch_list(Table, Number, Status):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Query = f"SELECT id FROM {Table} "
		# If the latest poll is requested, return it whether it’s active or not
		if Status == "latest":
			Query += "ORDER BY id DESC LIMIT %s"
		else:
			if Status == "active":
				Query += "WHERE active = TRUE "
			elif Status == "closed":
				Query += "WHERE active = FALSE "
			Query += "ORDER BY active DESC, id DESC LIMIT %s"
		Values = [Number]
		Cursor.execute(Query, Values)
		Results = Cursor.fetchall()
		Polls = []
		for Result in Results:
			Poll_ID = Result["id"]
			Infos_poll = Polls_fetch(Table, Poll_ID)
			if Infos_poll:
				Polls.append(Infos_poll)
		# Sort the list from oldest to newest
		Polls.reverse()
		return Polls
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Polls_vote(Table, Poll_ID, Pseudo, Choice_index, Proxy_holder=None):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Infos_poll = Polls_fetch(Table, Poll_ID)
		if not Infos_poll:
			return False
		Votes = Infos_poll["Votes"]
		Votes[Pseudo] = Choice_index
		Query = f"UPDATE {Table} SET votes = %s"
		Values = [json.dumps(Votes)]
		if Proxy_holder:
			Proxies = Infos_poll["Proxies"]
			Proxies[Pseudo] = Proxy_holder
			Query += ", proxies = %s"
			Values.append(json.dumps(Proxies))
		Query += " WHERE id = %s"
		Values.append(Poll_ID)
		Cursor.execute(Query, Values)
		Connection.commit()
		return True
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		sys.exit(1)
	finally:
		Cursor.close()
		Connection.close()

def Polls_unvote(Table, Poll_ID, Votes):
	Connection = Connect_DB()
	Cursor = Connection.cursor()
	try:
		if not Table.isidentifier():
			raise ValueError(f"[DB] Error: {Table} is an invalid table name.")
		Query = f"UPDATE {Table} SET votes = %s WHERE id = %s"
		Values = [json.dumps(Votes), Poll_ID]
		Cursor.execute(Query, Values)
		Connection.commit()
		return True
	except MySQLdb.Error as Error:
		print(f"[DB] Error: {Error}")
		return False
	finally:
		Cursor.close()
		Connection.close()
