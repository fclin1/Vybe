import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Button, View
import yt_dlp
import spotipy
from spotipy.oauth2 import SpotifyClientCredentials
import asyncio
import random
import datetime
from config import *

# --- SETUP ---
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix='!', intents=intents)

# Spotify Setup
sp = spotipy.Spotify(auth_manager=SpotifyClientCredentials(client_id=SPOTIFY_CLIENT_ID,
                                                           client_secret=SPOTIFY_CLIENT_SECRET))

# Queue System: {guild_id: [list of songs]}
queues = {}
history = {} 
is_shutting_down = False

# --- FFMPEG CONFIGURATION ---
# IMPORTANT: If you still get "ffmpeg was not found", uncomment the 'executable' line
# and paste your full path (e.g. r"C:\ffmpeg\bin\ffmpeg.exe")
FFMPEG_OPTIONS = {
    'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5',
    'options': '-vn',
    # 'executable': r"C:\Users\YOUR_USER\path\to\ffmpeg.exe"
}

YDL_OPTIONS = {'format': 'bestaudio', 'noplaylist': True}

@bot.event
async def on_ready():
    print(f'Logged in as {bot.user}')
    # Remember: You must type '!sync' in your Discord server to activate the slash commands.

@bot.event
async def on_voice_state_update(member, before, after):
    if member.id == bot.user.id and before.channel is not None and after.channel is None:
        guild_id = before.channel.guild.id
        if guild_id in queues:
            queues[guild_id] = []
        if guild_id in history:
            history[guild_id] = []
        print(f"Bot was disconnected from a voice channel in guild {guild_id}. Queue and history cleared.")

@bot.event
async def on_close():
    global is_shutting_down
    is_shutting_down = True
    print("Bot is closing. Clearing all queues and history.")
    queues.clear()
    history.clear()



# --- UI CLASSES (BUTTONS) ---

class PlayerControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None) # Buttons persist
    
    # --- Row 0: Core Controls ---
    @discord.ui.button(label="Pause", style=discord.ButtonStyle.secondary, emoji="⏸️", row=0)
    async def pause_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = interaction.guild.voice_client
        if vc:
            if vc.is_playing():
                vc.pause()
                button.label = "Resume"
                button.emoji = "▶️"
                await interaction.response.edit_message(view=self)
            elif vc.is_paused():
                vc.resume()
                button.label = "Pause"
                button.emoji = "⏸️"
                await interaction.response.edit_message(view=self)
        else:
            await interaction.response.send_message("I am not connected!", ephemeral=True)

    @discord.ui.button(label="Skip", style=discord.ButtonStyle.secondary, emoji="⏭️", row=0)
    async def skip_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = interaction.guild.voice_client
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop() # Triggers play_next
            await interaction.response.send_message("Skipped!", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)

    @discord.ui.button(label="Stop", style=discord.ButtonStyle.danger, emoji="⏹️", row=0)
    async def stop_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = interaction.guild.voice_client
        if vc:
            if interaction.guild.id in queues:
                queues[interaction.guild.id] = []
            vc.stop()
            await vc.disconnect()
            await interaction.response.send_message("Stopped and disconnected.", ephemeral=True)

    # --- Row 1: Queue Management ---
    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, emoji="⏮️", row=1)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild_id = interaction.guild.id
        if guild_id in history and len(history[guild_id]) >= 2:
            current = history[guild_id].pop() 
            previous = history[guild_id].pop()
            queues[guild_id].insert(0, current) 
            queues[guild_id].insert(0, previous) 
            
            if interaction.guild.voice_client:
                interaction.guild.voice_client.stop()
                await interaction.response.send_message("Going back...", ephemeral=True)
        else:
            await interaction.response.send_message("No history to go back to!", ephemeral=True)
            
    @discord.ui.button(label="Shuffle", style=discord.ButtonStyle.secondary, emoji="🔀", row=1)
    async def shuffle_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild.id in queues and queues[interaction.guild.id]:
            random.shuffle(queues[interaction.guild.id])
            await interaction.response.send_message("Queue shuffled!", ephemeral=True)
        else:
            await interaction.response.send_message("Queue is empty.", ephemeral=True)

    @discord.ui.button(label="Queue", style=discord.ButtonStyle.secondary, emoji="📜", row=1)
    async def queue_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild.id in queues and queues[interaction.guild.id]:
            list_str = "\n".join([f"{i+1}. {q}" for i, q in enumerate(queues[interaction.guild.id][:10])])
            await interaction.response.send_message(f"**Up Next:**\n{list_str}", ephemeral=True)
        else:
            await interaction.response.send_message("Queue is empty.", ephemeral=True)

# --- HELPER FUNCTIONS ---

def search_youtube(query):
    with yt_dlp.YoutubeDL(YDL_OPTIONS) as ydl:
        try:
            info = ydl.extract_info(f"ytsearch:{query}", download=False)['entries'][0]
            return {
                'url': info['url'], 
                'title': info['title'],
                'duration': info.get('duration', 0),
                'thumbnail': info.get('thumbnail', None),
                'uploader': info.get('uploader', 'Unknown Artist'),
                'webpage_url': info.get('webpage_url', None)
            }
        except Exception:
            return None

def get_spotify_tracks(url):
    results = []
    try:
        if "track" in url:
            track = sp.track(url)
            results.append(f"{track['name']} {track['artists'][0]['name']}")
        elif "playlist" in url:
            playlist = sp.playlist_tracks(url)
            for item in playlist['items']:
                track = item['track']
                if track:
                    results.append(f"{track['name']} {track['artists'][0]['name']}")
        elif "album" in url:
            album = sp.album_tracks(url)
            for track in album['items']:
                results.append(f"{track['name']} {track['artists'][0]['name']}")
        elif "artist" in url:
            artist_top_tracks = sp.artist_top_tracks(url)
            for track in artist_top_tracks['tracks']:
                results.append(f"{track['name']} {track['artists'][0]['name']}")
    except spotipy.exceptions.SpotifyException as e:
        print(f"Could not fetch Spotify tracks: {e}")
        return [] # Return empty list on error (e.g., private playlist)
    
    return results

async def play_next(guild, voice_client, text_channel):
    if is_shutting_down:
        return
        
    if guild.id in queues and queues[guild.id]:
        # Move current song to history
        if guild.id not in history:
            history[guild.id] = []
        
        song_query = queues[guild.id].pop(0)
        
        # Run synchronous search in an executor to avoid blocking the event loop
        data = await bot.loop.run_in_executor(
            None, # Use the default executor
            search_youtube, # Function to run
            song_query # Arguments to the function
        )
        
        if data:
            history[guild.id].append(song_query)
            try:
                source = await discord.FFmpegOpusAudio.from_probe(data['url'], **FFMPEG_OPTIONS)
                
                # RECURSIVE PLAY
                voice_client.play(source, after=lambda e: None if is_shutting_down else bot.loop.create_task(play_next(guild, voice_client, text_channel)))
                
                # --- CREATE EMBED ---
                embed = discord.Embed(
                    title="Now Playing",
                    description=f"[{data['title']}]({data['webpage_url']})",
                    color=discord.Color.from_rgb(255, 20, 147) # Hot Pink
                )
                duration_str = str(datetime.timedelta(seconds=data['duration']))
                embed.add_field(name="Duration", value=duration_str, inline=True)
                embed.add_field(name="Artist", value=data['uploader'], inline=True)
                
                if data['thumbnail']:
                    embed.set_thumbnail(url=data['thumbnail'])
                
                # Send Embed with Buttons
                view = PlayerControlView()
                await text_channel.send(embed=embed, view=view)

            except Exception as e:
                if not is_shutting_down:
                    await text_channel.send(f"Error playing track: {e}")
                    await play_next(guild, voice_client, text_channel)
        else:
            if not is_shutting_down:
                await text_channel.send("Could not find song.")
                await play_next(guild, voice_client, text_channel)
    else:
        if not is_shutting_down:
            await text_channel.send("Queue is empty!")

# --- COMMANDS ---

@bot.command()
async def sync(ctx):
    synced = await bot.tree.sync()
    await ctx.send(f"Synced {len(synced)} commands! (You may need to restart Discord/CTRL+R to see them)")

@bot.tree.command(name="play", description="Plays a song/playlist or adds it to the queue.")
@app_commands.describe(search="Link or song name") 
async def play(interaction: discord.Interaction, search: str):
    await interaction.response.defer()

    if not interaction.user.voice:
        await interaction.followup.send("You need to be in a voice channel!")
        return

    if not interaction.guild.voice_client:
        await interaction.user.voice.channel.connect()

    guild_id = interaction.guild.id
    if guild_id not in queues:
        queues[guild_id] = []

    if "spotify.com" in search:
        tracks = get_spotify_tracks(search)
        if not tracks:
            await interaction.followup.send("Could not add songs. The playlist may be private or the link is invalid.")
            return

        queues[guild_id].extend(tracks)
        await interaction.followup.send(f"Added {len(tracks)} tracks from Spotify to queue.")
    else:
        queues[guild_id].append(search)
        await interaction.followup.send(f"Added to queue: **{search}**")

    if not interaction.guild.voice_client.is_playing():
        await play_next(interaction.guild, interaction.guild.voice_client, interaction.channel)

@bot.tree.command(name="skip", description="Skips the current song.")
async def skip(interaction: discord.Interaction):
    if interaction.guild.voice_client and interaction.guild.voice_client.is_playing():
        interaction.guild.voice_client.stop()
        await interaction.response.send_message("Skipped!")
    else:
        await interaction.response.send_message("Nothing is playing.", ephemeral=True)

@bot.tree.command(name="queue", description="Displays the next 10 songs.")
async def queue(interaction: discord.Interaction):
    if interaction.guild.id in queues and queues[interaction.guild.id]:
        list_str = "\n".join([f"{i+1}. {q}" for i, q in enumerate(queues[interaction.guild.id][:10])])
        await interaction.response.send_message(f"**Up Next:**\n{list_str}")
    else:
        await interaction.response.send_message("Queue is empty.", ephemeral=True)

@bot.tree.command(name="shuffle", description="Shuffles the current queue.")
async def shuffle(interaction: discord.Interaction):
    if interaction.guild.id in queues and queues[interaction.guild.id]:
        random.shuffle(queues[interaction.guild.id])
        await interaction.response.send_message("Queue shuffled!")
    else:
        await interaction.response.send_message("Queue is empty.", ephemeral=True)

@bot.tree.command(name="back", description="Plays the previous song.")
async def back(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    if guild_id in history and len(history[guild_id]) >= 2:
        current = history[guild_id].pop() 
        previous = history[guild_id].pop()
        queues[guild_id].insert(0, current) 
        queues[guild_id].insert(0, previous) 
        
        if interaction.guild.voice_client:
            interaction.guild.voice_client.stop()
            await interaction.response.send_message("Going back...")
    else:
        await interaction.response.send_message("No history to go back to!", ephemeral=True)

@bot.tree.command(name="stop", description="Stops music and disconnects.")
async def stop(interaction: discord.Interaction):
    if interaction.guild.voice_client:
        queues[interaction.guild.id] = []
        await interaction.guild.voice_client.disconnect()
        await interaction.response.send_message("Stopped and disconnected.")
    else:
        await interaction.response.send_message("I'm not in a voice channel.", ephemeral=True)


async def main():
    async with bot:
        await bot.start(DISCORD_TOKEN)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Caught keyboard interrupt. Shutting down gracefully.")