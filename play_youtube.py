import sys
import subprocess
import webbrowser
import urllib.parse

def play_first_youtube(query):
    """Play first YouTube video for query using yt-dlp + mpv"""
    try:
        # Use yt-dlp to get best stream URL
        result = subprocess.run(
            ['yt-dlp', '-f', 'best', '--get-url', f'ytsearch:{query}'],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode == 0 and result.stdout.strip():
            url = result.stdout.strip()
            # Use mpv for fastest playback
            subprocess.run(['mpv', '--ytdl-format', 'best', url], 
                         capture_output=True, timeout=15)
        else:
            # Fallback: open in browser
            webbrowser.open(f'https://www.youtube.com/results?search_query={urllib.parse.quote(query)}')
    except Exception as e:
        print(f"Error: {e}")
        webbrowser.open(f'https://www.youtube.com/results?search_query={urllib.parse.quote(query)}')

if __name__ == '__main__':
    if len(sys.argv) > 1:
        query = ' '.join(sys.argv[1:])
        play_first_youtube(query)
    else:
        print("Usage: play [song/artist name]")