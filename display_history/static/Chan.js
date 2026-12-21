(async() => {

const Messages_container = document.getElementById("messages");
if (!Messages_container)
	return;

const Messages = document.getElementById("messages");
// Retrieve variables from URL: domain.tld/chan/<Server_ID>/<Chan_ID>
const URL_variables = window.location.pathname.split("/");
const Server_ID = URL_variables[2];
const Chan_ID = URL_variables[3];
// Each server has its own URL for files
let Storage_URL = "";
// Prevent concurrent loads when the user scrolls quickly and hits the top repeatedly
let Is_loading = false;
// Cursor used when fetching messages older than the currently oldest one
let Next_cursor = null;
// Date of the message at the top of the page
let UTaM_top_page = null;

async function Load_Storage_URL(){
	const Params = new URLSearchParams({Server_ID});
	const Response = await fetch(`/api/storage-url?${Params}`);
	if (!Response.ok)
		throw new Error("Couldn’t retrieve Storage_URL");
	const Data = await Response.json();
	Storage_URL = Data.Storage_URL.replace(/\/+$/, "") + "/";
}

async function Load_chans(){
	const Response = await fetch(`/api/server/${Server_ID}/chans`);
	if (!Response.ok)
		return;
	const Data = await Response.json();
	const Chans_panel = document.getElementById("chans_panel");
	Chans_panel.innerHTML = "";
	Data.Chans.forEach(Chan => {
		const Div = document.createElement("div");
		Div.className = "chan_entry";
		Div.textContent = Chan.name;
		if (Chan.id === Chan_ID)
			Div.classList.add("active");
		Div.addEventListener("click", () => {
			window.location.href = `/chan/${Server_ID}/${Chan.id}`;
		});
		Chans_panel.appendChild(Div);
	});
}

// Convert a UTC timestamp string from the DB to a Date object in the browser’s local timezone
//function DB_to_local_time(DB_date){
//	if (!DB_date)
//		return null;
//	// We add “Z” because the time is stored in UTC in the DB
//	// “2025-12-24 02:00:00” will be interpreted as local time
//	// “2025-12-24T02:00:00Z” will be converted from UTC
//	const UTC_date = new Date(DB_date + "Z");
//	if (isNaN(UTC_date.getTime()))
//		return null;
//	return new Date(
//		UTC_date.getFullYear(), UTC_date.getMonth(), UTC_date.getDate(),
//		UTC_date.getHours(), UTC_date.getMinutes(), UTC_date.getSeconds()
//	);
//}

function DB_to_local_time(DB_date){
	if (!DB_date)
		return null;
	// Convert SQL-style datetime separators to ISO format.
	const ISO_date = DB_date.replace(" ", "T");
	// Add Z only if the timestamp doesn't already specify a timezone.
	const UTC_string = /(?:Z|[+-]\d{2}:\d{2})$/i.test(ISO_date)
		? ISO_date
		: ISO_date + "Z";
	const Date_object = new Date(UTC_string);
	if (isNaN(Date_object.getTime()))
		return null;
	return Date_object;
}

function Unix_time_at_midnight(Date_object){
	if (!(Date_object instanceof Date) || isNaN(Date_object.getTime()))
		return null;
	// A Date object corresponding to that day at midnight
	Calendar_date = new Date(
			Date_object.getFullYear(), Date_object.getMonth(), Date_object.getDate()
	)
	// getTime() returns the time between Unix epoch and that day at midnight, in milliseconds.
	// Since we want to speed up comparisons, we can divide by 1000 to get a Unix time in seconds,
	// and again by 100, because a Unix time at midnight will always end with two 0.
	// Math.floor() remove the fractional part, which allow comparison of ints rather than floats.
	return Math.floor(Calendar_date.getTime()/100000)
}

function Format_date(Date_object){
	if (!(Date_object instanceof Date) || isNaN(Date_object.getTime()))
		return {Date_part: "", Time_part: "", Full_timestamp: ""};
	const Year		= Date_object.getFullYear();
	const Month		= String(Date_object.getMonth() + 1).padStart(2, "0");
	const Day		= String(Date_object.getDate()).padStart(2, "0");
	const Hour		= String(Date_object.getHours()).padStart(2, "0");
	const Minutes	= String(Date_object.getMinutes()).padStart(2, "0");
	const Seconds	= String(Date_object.getSeconds()).padStart(2, "0");
	const Date_part = `${Day}/${Month}/${Year}`;
	const Time_part = `${Hour}:${Minutes}`;
	const Full_timestamp = `${Date_part} ${Hour}:${Minutes}:${Seconds}`;
	return {Date_part, Time_part, Full_timestamp};
}

function Format_deletion_date(Timestamp){
	const Date_object = DB_to_local_time(Timestamp);
	if (!Date_object)
		return "";
	return Format_date(Date_object).Full_timestamp;
}

function Create_date_separator(Date_object){
	const Div = document.createElement("div");
	Div.className = "date_separator";
	Div.textContent = Format_date(Date_object).Date_part;
	return Div;
}

// DOM-based HTML escape
function Escape_HTML(Text){
	const Div = document.createElement("div");
	Div.textContent = Text;
	return Div.innerHTML;
}

function Normalize_content(Text){
	if (!Text)
		return "";
	// Trim whitespaces and escape
	let Safe = Escape_HTML(Text.trim());
	// Convert URLs into links
	const URL_regex = /\b(https?:\/\/[^\s<]+|www\.[^\s<]+)/gi;
	Safe = Safe.replace(URL_regex, Match => {
		// Separate trailing punctuation
		let Target = Match;
		let Trailing = "";
		const Ending_punctuation = Match.match(/[.…,!?;:]+$/);
		if (Ending_punctuation){
			Trailing = Ending_punctuation[0];
			Target = Match.slice(0, -Trailing.length);
		}
		// Only strip unmatched closing parentheses, to avoid breaking links that contain them
		if (Target.includes("(") || Target.includes(")")) {
			let Open_parentheses = 0;
			for (let Index = 0; Index < Target.length; Index++) {
				if (Target[Index] === "(") Open_parentheses++;
				else if (Target[Index] === ")") Open_parentheses--;
			}
			// If there are unmatched closing parentheses at the end
			while (Open_parentheses < 0 && Target.endsWith(")")) {
				Trailing = ")" + Trailing;
				Target = Target.slice(0, -1);
				Open_parentheses++;
			}
		}
		let Text_link = Target;
		// If the URL starts with www prepend https://
		if (!/^https?:\/\//i.test(Target))
			Target = "https://" + Target;
		const Escaped_target = Target.replace(/"/g, "&quot;");
		let Title = "";
		if (Target.length < 100)
			Text_link = Target;
		// Shorten displayed text
		else{
			Text_link = Target.slice(0, 97) + "…";
			Title = `title="${Escaped_target}"`;
		}
		return `<a href="${Escaped_target}" ${Title} target="_blank" rel="noopener noreferrer">${Text_link}</a>${Trailing}`;
	});
	// Preserve line breaks
	Safe = Safe.replace(/\n/g, "<br>");
	return Safe
}

function Get_message_text(Content_history){
	if (!Content_history)
		return "";

	// Support the legacy plain-text format
	if (typeof Content_history === "string"){
		try{
			Content_history = JSON.parse(Content_history);
		}catch(Error){
			return Normalize_content(Content_history);
		}
	}

	if (typeof Content_history !== "object" || Array.isArray(Content_history))
		return "";
	const Entries = Object.entries(Content_history);
	// Sort entries by timestamp, newest first
	Entries.sort(([Timestamp_A], [Timestamp_B]) =>
		Timestamp_B.localeCompare(Timestamp_A)
	);
	if (!Entries.length)
		return "";

	// Extract text from an entry
	function Extract_entry_text(Entry){
		if (typeof Entry === "string")
			return Entry;
		return Entry?.Text ?? "";
	}

	// Format the last edit timestamp as DD/MM/YY HH:MM:SS 
	function Format_edit_time(Timestamp){
		const Date_object = new Date(DB_to_local_time(Timestamp));
		if (isNaN(Date_object.getTime()))
			return "";
		const Day = String(Date_object.getDate()).padStart(2, "0");
		const Month = String(Date_object.getMonth() + 1).padStart(2, "0");
		const Year = Date_object.getFullYear();
		const Hours = String(Date_object.getHours()).padStart(2, "0");
		const Minutes = String(Date_object.getMinutes()).padStart(2, "0");
		const Seconds = String(Date_object.getSeconds()).padStart(2, "0");
		return `${Day}/${Month}/${Year} ${Hours}:${Minutes}:${Seconds}`;
	}

	// Display the original message in full
	let HTML = Normalize_content(Extract_entry_text(Entries[0][1]));

	// If the message was edited append the last edit date, and display previous versions
	if (Entries.length > 1){
		const Last_timestamp = Entries[0][0];
		const Edit_time = Format_edit_time(Last_timestamp);
		if (Edit_time)
			HTML += ` <span class="message_edited_label">(edited ${Edit_time})</span>`;
		// Display older versions below, newest to oldest
		for (let Index = 1; Index < Entries.length; Index++){
			const [Timestamp, Entry] = Entries[Index];
			const Entry_text = Extract_entry_text(Entry);
			const Edit_time = Format_edit_time(Timestamp);
			HTML += `<span class="message_previous_version">`;
			HTML += `${Entries.length - Index}: ${Normalize_content(Entry_text)}`;
			if (Edit_time)
				if (Index == Entries.length-1)
					HTML += ` <span class="message_edited_label">(posted ${Edit_time})</span>`;
				else
					HTML += ` <span class="message_edited_label">(edited ${Edit_time})</span>`;
			HTML += `</span>`;
		}
	}

	return HTML;
}

function Get_message_attachments(Content_history){
	if (!Content_history)
		return [];
	// The API may return content_history as a JSON string
	if (typeof Content_history === "string"){
		try{
			Content_history = JSON.parse(Content_history);
		}catch(Error){
			console.error("Could not parse content_history:", Error);
			return [];
		}
	}
	if (typeof Content_history !== "object" || Array.isArray(Content_history))
		return [];

	const Attachments = new Map();
	// Process entries chronologically, from oldest to newest
	const Entries = Object.entries(Content_history)
		.sort(([Timestamp_A], [Timestamp_B]) =>
			Timestamp_A.localeCompare(Timestamp_B)
		);

	Entries.forEach(([Timestamp, Entry]) => {
		if (!Entry || typeof Entry !== "object")
			return;

		// Register attachments present in this entry
		if (Array.isArray(Entry.Attachments)){
			Entry.Attachments.forEach(Filename => {
				if (!Filename)
					return;
				Attachments.set(Filename, {
					Filename,
					Deleted: false,
					Deletion_timestamp: null
				});
			});
		}

		// Mark attachments deleted in this entry
		if (Array.isArray(Entry.Deleted_attachments)){
			Entry.Deleted_attachments.forEach(Filename => {
				if (!Filename)
					return;
				Attachments.set(Filename, {
					Filename,
					Deleted: true,
					Deletion_timestamp: Timestamp
				});
			});
		}
	});
	return Array.from(Attachments.values());
}

function Get_attachment_URL(Filename){
	return Storage_URL + encodeURI(Filename);
}

function Is_file_an_image(Path){
	if (!Path)
		return false;
	return /\.(png|jpe?g|gif|webp)$/i.test(Path);
}

function File_icon(Path){
	Icon = "📎";
	if (!Path)
		return Icon;
	const Extension = Path.split(".").pop().toLowerCase();
	if (Extension === "pdf")
		Icon = "📄";
	if (Extension === "txt")
		Icon = "📃";
	if (Extension === "zip" || Extension === "rar" || Extension === "7z")
		Icon = "🗜️";
	return Icon;
}

function Create_message_element(Message, Date_object){
	const Date_message = Format_date(Date_object);

	const Is_expired = Boolean(Message.expired);
	const Is_deleted = Boolean(Message.deletion_date);
	const Message_deletion_date = Is_deleted
			? Format_deletion_date(Message.deletion_date)
			: "";
	const Deleted_class = Is_deleted
			? " deleted_message"
			: "";
	// Expiration takes priority if both fields are set by mistake
	const Absent_from_Discord_label = Is_expired
		? `<span class="message_expired_label"> (expired)</span>`
		: Message_deletion_date
			? `<span class="message_deleted_label"> (deleted ${Escape_HTML(Message_deletion_date)})</span>`
			: "";

	let HTML_attachments = "";
	// Retrieve every attachment mentioned anywhere in the message history
	const Files = Get_message_attachments(Message.content_history);
	if (Files.length){
		const Image_files = Files.filter(File => Is_file_an_image(File.Filename));
		const Other_files = Files.filter(File => !Is_file_an_image(File.Filename));
		HTML_attachments = `<div class="attachments">`;
		// Just one image = max-height 350px
		if (Image_files.length === 1 && !Other_files.length)
			Image_class = "one_image";
		// Multiple images, or one image and other file(s) = 150x150px thumbnails
		else
			Image_class = "multiple_images";

		// Display images
		if (Image_files.length){
			let HTML_images = "";
			Image_files.forEach(File => {
				const Filename = File.Filename;
				const Deleted_class = File.Deleted ? " deleted_attachment" : "";
				let Hover_name = Filename.split("/").pop();
				// If the filename starts with “YYYYMMDD—”, don’t display it on hover
				Hover_name = Hover_name.replace(/^\d{8}—/, "");
				Hover_name = Hover_name.replace(/_/g, " ");
				// Remove extension
				Hover_name = Hover_name.replace(/\.[^.]+$/, "");
				Hover_name = Escape_HTML(Hover_name);
				let Deletion_label = "";
				if (File.Deleted && File.Deletion_timestamp){
					const Attachment_deletion_date = Format_deletion_date(File.Deletion_timestamp);
					Deletion_label = `<span class="attachment_deletion_date">
							🗑️${Escape_HTML(Attachment_deletion_date)}</span>`;
				}
				HTML_images += `
						<div class="attachment_item${Deleted_class}">
							<img src="${Get_attachment_URL(Filename)}"
								title="${Hover_name}" loading="lazy">
							${Deletion_label}
						</div>
				`;
			});
			HTML_attachments += `<div class="${Image_class}">${HTML_images}</div>`;
		}

		// Display non-image files
		if (Other_files.length){
			let HTML_files = `<div class="file_attachments">`;
			Other_files.forEach(File => {
				const Filename = File.Filename;
				const Icon = File_icon(Filename);
				const Display_filename = Filename.split("/").pop();
				const Deleted_class = File.Deleted ? " deleted_attachment" : "";
				const Hover_name = Escape_HTML(Display_filename);
				let Displayed_name = Display_filename.replace(/^\d{8}—/, "");
				// Limit displayed filename to 30 characters (add ellipsis if truncated)
				if (Displayed_name.length > 30)
					Displayed_name = Displayed_name.slice(0, 29) + "…";
				// Escape HTML after truncation, to avoid cutting inside HTML entities like &amp;
				Displayed_name = Escape_HTML(Displayed_name);
				let Deletion_label = "";
				if (File.Deleted && File.Deletion_timestamp){
					const Attachment_deletion_date = Format_deletion_date(File.Deletion_timestamp);
					Deletion_label = `<span class="attachment_deletion_date">
							🗑️${Escape_HTML(Attachment_deletion_date)}</span>`;
				}
				HTML_files += `
						<div class="attachment_item${Deleted_class}">
							<a class="file_attachment"
									href="${Get_attachment_URL(Filename)}"
									target="_blank" rel="noopener noreferrer">
								<span class="file_icon">${Icon}</span>
								<span class="file_name" title="${Hover_name}"> 
									&nbsp;${Displayed_name}
								</span>
							</a>
							${Deletion_label}
						</div>
				`;
			});
			HTML_files += `</div>`;
			HTML_attachments += HTML_files;
		}
		HTML_attachments += `</div>`;
	}

	const Div = document.createElement("div");
	Div.className = `message${Deleted_class}`;
	Div.innerHTML = `
		<div class="metadata">
			<span class="time"
				title="${Date_message.Full_timestamp}">${Date_message.Time_part}
			</span>
			<span class="user">${Escape_HTML(Message.user)}</span>
		</div>
		<div class="content_block">
			<span class="content">${Get_message_text(Message.content_history)}${Absent_from_Discord_label}</span>
			${HTML_attachments}
		</div>
	`;
	return Div;
}

// Loads either the initial batch (Initial=true), or older messages when scrolling up
async function Load_messages(Initial=false){
	// Abort if already loading. Or abort if no more messages to load (meaning if Next_cursor is
	// null even though it’s no longer the first call)
	if (Is_loading || (!Initial && Next_cursor === null))
		return;
	Is_loading = true;

	const Params = new URLSearchParams({
		Server_ID,
		Chan_ID
	});
	if (!Initial)
		Params.append("Before", Next_cursor);

	// Save current scroll height so we can restore position after prepending the older messages
	const Old_scroll_height = Messages_container.scrollHeight;

	const Response = await fetch(`/api/messages?${Params}`);
	if (!Response.ok){
		Is_loading = false;
		return;
	}
	const Data = await Response.json();
	// If no messages are returned, the history is exhausted
	if (!Data.Messages || !Data.Messages.length){
		Next_cursor = null;
		Is_loading = false;
		Messages_container.removeEventListener("scroll", On_scroll);
		return;
	}

	// Build messages in a document fragment to avoid repeated layout recalculations
	const Fragment = document.createDocumentFragment();

	// Determine UTaM (Unix Time at Midnight) of the first and last messages of this batch
	const UTaM_top_batch = Unix_time_at_midnight(DB_to_local_time(Data.Messages[0].creation_date));
	// We reuse Date_bottom_batch. No need for a Date_top_batch variable since it wouldn’t be reused
	const Date_bottom_batch = DB_to_local_time(Data.Messages.at(-1).creation_date);
	const UTaM_bottom_batch = Unix_time_at_midnight(Date_bottom_batch);
	let UTaM_previous_message = UTaM_top_batch;

	Data.Messages.forEach(Message => {
		// Insert the date separators when needed, inside the current batch
		const Date_current_message = DB_to_local_time(Message.creation_date);
		const UTaM_current_message = Unix_time_at_midnight(Date_current_message);
		if (UTaM_current_message !== UTaM_previous_message)
			Fragment.appendChild(Create_date_separator(Date_current_message));
		UTaM_previous_message = UTaM_current_message;

		Fragment.appendChild(Create_message_element(Message, Date_current_message));
	});

	// Since messages are displayed from oldest to newest, but the batches are added at the top of
	// the page:
	// - date changes can be detected within a batch
	// - however, this non-linear order requires managing separately the date changes between the
	//   batches.
	// So we check if the date has changed between the message previously at the top of the page,
	// and the message at the bottom of the current batch. And if that’s the case, we insert a date
	// separator at the end of the current batch.
	// Unless it’s the initial load, because in that case UTaM_top_page will be null.
	if (!Initial && UTaM_bottom_batch !== UTaM_top_page)
		Fragment.appendChild(Create_date_separator(Date_bottom_batch));

	// Prepend the batch of older messages at the top
	Messages_container.prepend(Fragment);

	// Set scroll position so the view doesn’t jump. Use requestAnimationFrame twice to wait for
	// full layout
	requestAnimationFrame(() => {
		requestAnimationFrame(() => {
			if (Initial)
				New_scroll_height = Messages_container.scrollHeight;
			else
				New_scroll_height = Messages_container.scrollHeight - Old_scroll_height;
			Messages_container.scrollTo(0, New_scroll_height);
		});
	});

	// Update cursor for the next request
	Next_cursor = Data.Next_cursor;
	// Update the date of the message now at the top of the page
	UTaM_top_page = UTaM_top_batch;
	Is_loading = false;
}

// When the user scrolls near the top, load older messages
function On_scroll() {
	if (Messages_container.scrollTop <= 5)
		Load_messages();
}
Messages_container.addEventListener("scroll", On_scroll);

// Lightbox to show images fullscreen
const Lightbox = document.getElementById("lightbox");
const LB_image = document.getElementById("lightbox_image");
let LB_images = [];
let LB_index = -1;
let LB_zoom = 1;
let LB_offset_X = 0;
let LB_offset_Y = 0;
let LB_dragging = false;
let LB_drag_start_X = 0;
let LB_drag_start_Y = 0;
function Close_lightbox(){
	Lightbox.style.display = "none";
	LB_image.src = "";
	LB_image.style.transform = "";
	document.body.classList.remove("no_scroll");
}

// Zoom in the lightbox
Lightbox.addEventListener("wheel", (Event) => {
	Event.preventDefault();
	// Zoom step
	const Zoom_factor = 0.1;
	// Scroll up: zoom in
	if (Event.deltaY < 0)
		LB_zoom *= 1 + Zoom_factor;
	// Scroll down: zoom out
	else
		LB_zoom /= 1 + Zoom_factor;
	// Limit the zoom to 10 levels
	LB_zoom = Math.min(Math.max(LB_zoom, 1), 10);
	// Update view with current offsets
	LB_image.style.transform = `translate(${LB_offset_X}px, ${LB_offset_Y}px) scale(${LB_zoom})`;
}, { passive: false });

// Panning in lightbox with mouse drag
LB_image.addEventListener("mousedown", (Event) => {
	Event.preventDefault();
	LB_dragging = true;
	LB_drag_start_X = Event.clientX - LB_offset_X;
	LB_drag_start_Y = Event.clientY - LB_offset_Y;
});
LB_image.addEventListener("mousemove", (Event) => {
	if (!LB_dragging)
		return;
	LB_offset_X = Event.clientX - LB_drag_start_X;
	LB_offset_Y = Event.clientY - LB_drag_start_Y;
	LB_image.style.transform = `translate(${LB_offset_X}px, ${LB_offset_Y}px) scale(${LB_zoom})`;
});
LB_image.addEventListener("mouseup", () => {
	LB_dragging = false;
});

// Close the lightbox on double-click
Lightbox.addEventListener("dblclick", () => {
	Close_lightbox();
});

// Mouse events
Messages_container.addEventListener("click", Event => {
	// If an image is clicked, show it fullscreen in a lightbox
	if (Event.target.tagName === "IMG"){
		// Find parent message
		const Message_div = Event.target.closest(".message");
		if (!Message_div)
			return;
		// If the message contains multiple images, activate navigation with PageUp and PageDown
		LB_images = Array.from(
			Message_div.querySelectorAll(".one_image img, .multiple_images img")
		);
		LB_index = LB_images.indexOf(Event.target);
		if (LB_index === -1)
			return;
		document.body.classList.add("no_scroll");
		LB_image.src = Event.target.src;
		Lightbox.style.display = "flex";
		// Reset zoom and pan
		LB_image.style.transform = `translate(0px, 0px) scale(1)`;
		LB_zoom = 1;
		LB_offset_X = 0;
		LB_offset_Y = 0;
	}
});

// Keyboard shortcuts
document.addEventListener("keydown", Event => {
	if (Lightbox.style.display !== "flex")
		return;
	if (Event.key === "PageDown" || Event.key === " ") {
		// Wrap-around (last → first and first ← last)
		LB_index = (LB_index + 1) % LB_images.length;
		LB_zoom = 1;
		LB_offset_X = 0;
		LB_offset_Y = 0;
		LB_image.style.transform = "";
		LB_image.src = LB_images[LB_index].src;
		Event.preventDefault();
	}
	if (Event.key === "PageUp" || Event.key === "Backspace") {
		LB_index = (LB_index - 1 + LB_images.length) % LB_images.length;
		LB_zoom = 1;
		LB_offset_X = 0;
		LB_offset_Y = 0;
		LB_image.style.transform = "";
		LB_image.src = LB_images[LB_index].src;
		Event.preventDefault();
	}

	// Panning when the lightbox is zoomed
	const Pan_step = 50; // Each key press move the image of Pan_step pixels
	if (LB_zoom > 1) {
		switch (Event.key) {
			case "ArrowUp":
				LB_offset_Y += Pan_step;
				break;
			case "ArrowDown":
				LB_offset_Y -= Pan_step;
				break;
			case "ArrowLeft":
				LB_offset_X += Pan_step;
				break;
			case "ArrowRight":
				LB_offset_X -= Pan_step;
				break;
		}
		LB_image.style.transform = `translate(${LB_offset_X}px, ${LB_offset_Y}px) scale(${LB_zoom})`;
		Event.preventDefault();
	}

	// Close lightbox
	if (Event.key === "Escape"){
		Close_lightbox();
		Event.preventDefault();
	}
});

// Load_messages() need to wait for Load_Storage_URL() to finish
await Load_Storage_URL();
// Load_messages() don’t need to wait for Load_chans() to finish
Load_chans();
// Load_messages() depends on the result of another asynchronous function
await Load_messages(true);
Messages_container.focus();

})();
