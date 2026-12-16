#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import asyncio

from Config_manager import Config
import Discord_manager
import Commands_manager

async def main():
	from Gears import Load_plugins, Wait_for_events, Startup_failed, Stop_bot
	await Discord_manager.Init_webhooks()
	Bot_task = asyncio.create_task(Discord_manager.bot.start(Config["Discord"]["Token"]))
	Shutdown_task = asyncio.create_task(Commands_manager.Request_shutdown.wait())
	Startup_failed_task = asyncio.create_task(Startup_failed.wait())
	Commands_manager.Register_dynamic_commands()
	Load_plugins()
	try:
		await Wait_for_events(Bot_task, Shutdown_task, Startup_failed_task)
	finally:
		Shutdown_task.cancel()
		Startup_failed_task.cancel()
		await asyncio.gather(Shutdown_task, Startup_failed_task, return_exceptions=True)
		await Stop_bot()
	# Re-raise any exception from bot.start()
	await Bot_task

if __name__ == "__main__":
	asyncio.run(main())
