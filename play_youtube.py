import sys
import subprocess
import webbrowser
import urllib.parse

def play_first_youtube(query):
    """Play first YouTube video for query using yt-dlp + mpv (safe argument handling)."""
    clean_q = (query or "").strip()[:200]
    if not clean_q:
        print("Usage: play [song/artist name]")
        return
    try:
        # Use yt-dlp to get best stream URL
        result = subprocess.run(
            ['yt-dlp', '-f', 'best', '--get-url', '--', f'ytsearch:{clean_q}'],
            capture_output=True, text=True, timeout=10, shell=False
        )
        if result.returncode == 0 and result.stdout.strip():
            url = result.stdout.strip().splitlines()[0].strip()
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme in ('http', 'https') and parsed.netloc and not any(c in url for c in ('\r', '\n')):
                # Use `--` so the URL can never be interpreted as an mpv option
                subprocess.run(['mpv', '--ytdl-format=best', '--', url],
                             capture_output=True, timeout=15, shell=False)
                return
        # Fallback: open search page in browser
        webbrowser.open(f'https://www.youtube.com/results?search_query={urllib.parse.quote_plus(clean_q)}')
    except Exception as e:
        print(f"Error: {e}")
        webbrowser.open(f'https://www.youtube.com/results?search_query={urllib.parse.quote_plus(clean_q)}')

if __name__ == '__main__':
    if len(sys.argv) > 1:
        query = ' '.join(sys.argv[1:])
        play_first_youtube(query)
    else:
        print("Usage: play [song/artist name]")