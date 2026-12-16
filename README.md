# Harmonia

A Discord bot that saves history, display it on a website, and provides a bridge towards IRC.

# Code structure

The different sections of the bot are separated into modules.

Commands\_manager.py  
Manages commands issued by users.

Config\_manager.py  
Loads the configuration and localizations.

DB\_manager.py  
Manages database-related operations.

Discord\_manager.py  
Functions specific to Discord, like handling events concerning sent/deleted messages (on\_message/on\_raw\_message\_delete).

display\_history/  
Everything related to the web display of the history.

Gears.py  
A set of functions, either core to the bot’s operations, or used by multiple modules.

Harmonia.py  
The script used to start the bot.

History.py  
Manages history-related operations.

IRC\_manager.py  
Functions specific to IRC, using pydle.

plugins/  
A place to put additional code, such as new features or action handlers, without having to update
and reintegrate your code when a new version of the bot is released.

# Installation

I’m using the bot on Debian 13 (trixie).

#### Python virtual environment

The python3-pydle package in trixie isn’t usable, we need to create a venv with pip.

Sentence from the output of the pip command:  
“If you wish to install a non-Debian-packaged Python package, create a virtual environment. […] Make
sure you have python3-full installed.”

	# apt install python3-full

To build the package mysqlclient:

	# apt install python3-dev default-libmysqlclient-dev build-essential pkg-config

Create the virtual environment:

	% python3.13 -m venv ~/.local/pydle-python3.13
	% ~/.local/pydle-python3.13/bin/python -m pip install discord.py pydle PyYAML mysqlclient python-dateutil tzdata

When you’ll have to upgrade the venv:

	% ~/.local/pydle-python3.13/bin/python -m pip install --upgrade pip
	% ~/.local/pydle-python3.13/bin/python -m pip install --upgrade --log ~/pip_log-`date +%Y%m%d` discord.py pydle PyYAML mysqlclient python-dateutil tzdata

When you’ll upgrade your Linux distribution, the Python version will change and you’ll have to recreate the venv.

#### Database

Create a base, and a user with the following privileges on the base:

	SELECT, INSERT, UPDATE, DELETE

Fill in the mysqlclient section in your Config.yaml with the corresponding informations, then create
the tables below (collation utf8mb4\_unicode\_520\_ci). The creation\_date field of the
bot\_server\_messages table prevents the SQL requests of some functions from requiring a JSON
extraction.

	CREATE TABLE bot_server1_messages (
	    creation_date               TIMESTAMP NOT NULL,
	    chan_id                     BIGINT UNSIGNED NOT NULL,
	    message_id                  BIGINT UNSIGNED NOT NULL PRIMARY KEY,
	    reply_to                    BIGINT UNSIGNED NULL,
	    user                        VARCHAR(32) NOT NULL,
	    content_history             TEXT NOT NULL,
	    reactions                   JSON NULL,
	    relayed                     BOOLEAN NOT NULL DEFAULT FALSE,
	    expired                     BOOLEAN NOT NULL DEFAULT FALSE,
	    deletion_date               TIMESTAMP NULL
	);

	CREATE TABLE bot_server1_chans (
	    id                          BIGINT UNSIGNED NOT NULL PRIMARY KEY,
	    position                    INT UNSIGNED NOT NULL,
	    name                        VARCHAR(100) NOT NULL
	);

	CREATE TABLE bot_server1_reactions (
	    id                          INT AUTO_INCREMENT PRIMARY KEY,
	    date                        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
	    chan_id                     BIGINT NOT NULL,
	    message_id                  BIGINT NOT NULL,
	    emoji                       VARCHAR(100) COLLATE utf8mb4_bin NOT NULL,
	    count                       INT NOT NULL,
	    UNIQUE KEY unique_reaction (chan_id, message_id, emoji)
	);

	CREATE TABLE bot_users (
	    pseudo                      VARCHAR(255) NULL,
	    id                          INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
	    mail                        VARCHAR(255) NOT NULL,
	    first_name                  VARCHAR(255) NULL,
	    last_name                   VARCHAR(255) NULL,
	    language                    VARCHAR(20) NULL,
	    ml_pseudo                   VARCHAR(255) NULL,
	    wiki_pseudo                 VARCHAR(255) NULL,
	    irc_pseudo                  VARCHAR(255) NULL,
	    forum_pseudo                VARCHAR(255) NULL,
	    discord_username            VARCHAR(255) NULL,
	    discord_id                  BIGINT UNSIGNED NULL,
	    pseudo_displayed_on_discord VARCHAR(255) NULL,
	    discord_expiration_for_irc  INT UNSIGNED NULL,
	    history_keep_all            BOOLEAN NULL,
	    avatar_url                  VARCHAR(1024) NULL,
	    renewals                    JSON NULL,
	    contributions               JSON NULL,
	    last_medium                 VARCHAR(255) NULL
	);

	CREATE TABLE bot_polls (
	    id                          INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
	    creation_date               TIMESTAMP NOT NULL DEFAULT current_timestamp(),
	    user                        VARCHAR(255) NOT NULL,
	    question                    TEXT NOT NULL,
	    choices                     JSON NOT NULL,
	    votes                       JSON NULL,
	    proxies                     JSON NULL,
	    active                      BOOLEAN NOT NULL DEFAULT TRUE
	);

#### Configuration

	% git https://github.com/almic-stardust/harmonia
	% cd harmonia

Example of configuration file to modify:

	% mv Config_dist.yaml Config.yaml

Adjust the configuration to your needs. The Discord and mysqlclient sections are required, and the
Discord\_servers section must contain at least one entry. The other sections are optional, if you
don’t need a feature simply remove the corresponding section.

Example of localization file, to be adapted if necessary:

	% mv Localization_dist.yaml Localization.yaml

Finally, you can start the bot:

	% ~/.local/pydle-python3.13/bin/python3 Harmonia.py

# Web display of the history

Here is the procedure to set up this feature.

	% cd harmonia/display_history
	% for File in Config_manager.py Config.yaml Localization.yaml DB_manager.py ; ln -s ../$File

For performance, create composite indexes in the DB:

	CREATE INDEX Index_messages ON bot_server1_messages (chan_id, creation_date);
	CREATE INDEX Index_replies ON bot_server1_messages (reply_to);
	CREATE INDEX Index_deletions ON bot_server1_messages (chan_id, deletion_date);
	CREATE INDEX Index_expiration ON bot_server1_messages (relayed, expired, creation_date);

The ASGI server I use is Uvicorn. On the system where you want to run it:

	# apt install uvicorn
	% python3 -m uvicorn --host localhost --port 60100 --proxy-headers --forwarded-allow-ips=localhost --reload Main:Display_history

Or, if you must have the very latest version:

	% python3 -m venv ~/.local/uvicorn-python3.13
	% ~/.local/uvicorn-python3.13/bin/pip install uvicorn fastapi PyYAML mysqlclient
	% ~/.local/uvicorn-python3.13/bin/uvicorn --host localhost --port 60100 --proxy-headers --forwarded-allow-ips=localhost --reload Main:Display_history

Then you need to configure nginx (for example), with a site acting as a reverse proxy towards
localhost:60100. You also need a nginx alias /static/ for harmonia/display\_history/static/ and
another nginx alias /attachments/ for the storage folder specified in Config.yaml. Once this is
done, the history should be accessible at:

	https://domain.tld/chan/server_id/chan_id

It could be useful to create a SystemD unit, so that Uvicorn starts when the system boots. If you
read French, I wrote a [tutorial for Uvicorn](https://almic.fr/blog/2026/01/19/asgi-uvicorn/)
(nginx configuration and SystemD unit).

# Import a user base from HelloAsso

A script is provided to import CSV files supplied by HelloAsso, and populate the bot\_users table.

	% cd harmonia/utils
	% for File in Config_manager.py Config.yaml Localization.yaml DB_manager.py ; ln -s ../$File
	% chmod +x Import_HelloAsso_CSV.py
	% for File in *csv ; ./Import_HelloAsso_CSV.py $File
