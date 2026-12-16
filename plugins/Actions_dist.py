# -*- coding: utf-8 -*-

import discord

from Config_manager import Config, L10n

def Is_moderator(Member):
	return isinstance(Member, discord.Member) and (
			Member.guild_permissions.administrator
			or Member.guild_permissions.manage_messages
	)

class Schedule_meeting_modal(discord.ui.Modal, title="Meeting proposal"):

	Meeting_name = discord.ui.TextInput(
			label="Meeting subject",
			placeholder="What is the meeting about?",
			max_length=100
	)
	Date = discord.ui.TextInput(
			label="Proposed date and time",
			placeholder="e.g. DD/MM/YYYY at HH:MM",
			max_length=100
	)
	Duration = discord.ui.TextInput(
			label="Estimated duration",
			placeholder="e.g. 1 hour",
			max_length=50,
			required=False
	)
	Participants = discord.ui.TextInput(
			label="Participants",
			placeholder="Who should attend?",
			max_length=200,
			required=False
	)
	Agenda = discord.ui.TextInput(
			label="Additional information",
			placeholder="Topics to discuss, preparation, etc.",
			style=discord.TextStyle.paragraph,
			required=False,
			max_length=1000
	)

	async def on_submit(self, Interaction):
		if not Is_moderator(Interaction.user):
			await Interaction.response.send_message(
					"Only moderators can submit meeting proposals.",
					ephemeral=True
			)
			return
		Embed = discord.Embed(
				title=f"Meeting proposal: {self.Meeting_name.value}",
				color=discord.Color.blue()
		)
		Embed.add_field(
				name="Proposed date and time",
				value=self.Date.value,
				inline=False
		)
		Embed.add_field(
				name="Estimated duration",
				value=self.Duration.value or "Not specified",
				inline=True
		)
		Embed.add_field(
				name="Participants",
				value=self.Participants.value or "Not specified",
				inline=True
		)
		Embed.add_field(
				name="Agenda",
				value=self.Agenda.value or "Not specified",
				inline=False
		)
		Embed.set_footer(
				text=f"Proposed by {Interaction.user.display_name}"
		)
		await Interaction.channel.send(embed=Embed)
		await Interaction.response.send_message(
			"Meeting proposal posted.",
			ephemeral=True
		)

class Schedule_meeting_view(discord.ui.View):
	def __init__(self):
		super().__init__(timeout=900)
	@discord.ui.button(
			label="Propose a meeting",
			style=discord.ButtonStyle.primary,
			emoji="📅"
	)
	async def Schedule_button(self, Interaction, Button):
		if not Is_moderator(Interaction.user):
			await Interaction.response.send_message(
				"Only moderators can propose meetings.",
				ephemeral=True
			)
			return
		await Interaction.response.send_modal(Schedule_meeting_modal())

async def Schedule_meeting(Infos_server, Chan):
	Embed = discord.Embed(
		title="Support meeting",
		description=(
				"Use the button below to submit a meeting proposal.\n"
				"Include the proposed date, time, duration, participants and topics to discuss.\n"
				"The proposal will be published in this chan so that members can coordinate."
		),
		color=discord.Color.blue()
	)
	await Chan.send(embed=Embed, view=Schedule_meeting_view())
