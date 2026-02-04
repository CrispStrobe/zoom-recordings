# Zoom Recordings Manager

A python command-line tool for managing Zoom cloud recordings with support for batch downloads, filtering, and automated organization.

## Features

✨ **Comprehensive Recording Management**
- List all recordings across your Zoom account
- Download recordings with flexible filtering
- Delete or trash recordings
- Recover recordings from trash
- Export recording lists to CSV/JSON

🎯 **Smart Filtering**
- Filter by date range
- Filter by host/account
- Search by meeting title
- Filter by file type (video, audio, transcript, chat)
- Filter by file size
- Select specific meetings by ID

📁 **Flexible Organization**
- Customizable naming patterns
- Organize by account, date, or title
- Skip existing files automatically
- Resume interrupted downloads

⚡ **Performance**
- Parallel downloads with configurable workers
- Automatic retry on failures
- Progress tracking with detailed statistics
- Resume capability for failed downloads

🔐 **Secure**
- Server-to-Server OAuth authentication
- No password storage required
- Automatic token refresh

## Requirements

- Python 3.7 or higher
- Zoom Server-to-Server OAuth credentials (Account ID, Client ID, Client Secret)

## Installation

1. Clone this repository:
```bash
git clone https://github.com/CrispStrobe/zoom-recordings.git
cd zoom-recordings
```

2. Install dependencies:
```bash
pip install requests tqdm
```

3. Create a configuration file:
```bash
cp zoom-config-example.json zoom-config.json
```

4. Edit `zoom-config.json` with your Zoom OAuth credentials:
```json
{
  "account_id": "YOUR_ACCOUNT_ID",
  "client_id": "YOUR_CLIENT_ID",
  "client_secret": "YOUR_CLIENT_SECRET",
  "download_dir": "./recordings",
  "naming_pattern": "{account}/{date}/{title}",
  "skip_existing": true,
  "max_retries": 3,
  "max_workers": 3
}
```

## Getting Zoom OAuth Credentials

1. Go to [Zoom App Marketplace](https://marketplace.zoom.us/)
2. Click "Develop" → "Build App"
3. Choose "Server-to-Server OAuth"
4. Fill in the app details
5. Add required scopes:
   - `cloud_recording:read:list_user_recordings:admin`
   - `cloud_recording:read:recording:admin`
   - `cloud_recording:write:recording_registrant:admin`
   - `cloud_recording:delete:meeting_recording:admin`
   - `user:read:list_users:admin`
6. Activate the app and copy your credentials

## Configuration

### Configuration File (`zoom-config.json`)

| Field | Description | Default |
|-------|-------------|---------|
| `account_id` | Zoom Account ID | Required |
| `client_id` | OAuth Client ID | Required |
| `client_secret` | OAuth Client Secret | Required |
| `download_dir` | Base directory for downloads | `"."` |
| `naming_pattern` | File path pattern | `"{account}/{date}/{title}"` |
| `date_format` | Date format for paths | `"%Y-%m-%d"` |
| `skip_existing` | Skip already downloaded files | `true` |
| `max_retries` | Download retry attempts | `3` |
| `max_workers` | Parallel download threads | `3` |

### Naming Pattern Variables

- `{account}` - Account name from email (before @)
- `{email}` - Full email address
- `{date}` - Recording date (customizable format)
- `{title}` - Meeting title (sanitized)
- `{year}` - Year (YYYY)
- `{month}` - Month (MM)
- `{day}` - Day (DD)
- `{id}` - Meeting ID
- `{uuid}` - Meeting UUID

**Examples:**
```
{account}/{date}/{title}           → john.doe/2026-01-15/Team Meeting
{email}/{year}/{month}/{title}     → john@company.com/2026/01/Team Meeting
{year}-{month}/{account}/{title}   → 2026-01/john.doe/Team Meeting
```

## Usage

### Validate Configuration

Test your credentials and API access:
```bash
python zoom_dl.py validate
```

### List Recordings

List all recordings from the last 90 days:
```bash
python zoom_dl.py list
```

**With filters:**
```bash
# Specific date range
python zoom_dl.py list --from 2025-01-01 --to 2026-02-04

# Search by title
python zoom_dl.py list --search "standup"

# Filter by account
python zoom_dl.py list --account stroebele

# Minimum duration (in minutes)
python zoom_dl.py list --min-duration 60

# Show detailed file information
python zoom_dl.py list --details

# Show summary statistics
python zoom_dl.py list --summary

# Export to CSV
python zoom_dl.py list --export csv --export-file recordings.csv

# Export to JSON
python zoom_dl.py list --export json

# Specific meeting IDs
python zoom_dl.py list --id 12345678 --id 87654321
```

### Download Recordings

Download all recordings from the last 90 days:
```bash
python zoom_dl.py download
```

**With filters and options:**
```bash
# Specific date range
python zoom_dl.py download --from 2025-01-01 --to 2026-02-04

# Specific account
python zoom_dl.py download --account doe

# Only video files
python zoom_dl.py download --type video

# Multiple file types
python zoom_dl.py download --type video --type transcript --type chat

# All file types
python zoom_dl.py download --type all

# File size filters (in MB)
python zoom_dl.py download --min-size 10 --max-size 500

# Custom directory
python zoom_dl.py download --dir ./my-recordings

# Custom naming pattern
python zoom_dl.py download --pattern "{email}/{year}/{month}/{title}"

# Parallel downloads (5 workers)
python zoom_dl.py download --workers 5

# Re-download existing files
python zoom_dl.py download --no-skip

# Dry run (preview without downloading)
python zoom_dl.py download --dry-run

# Interactive selection
python zoom_dl.py download --interactive

# Specific meetings
python zoom_dl.py download --id 12345678 --id 87654321

# Search filter
python zoom_dl.py download --search "team meeting"
```

### Delete Recordings

Move recordings to trash:
```bash
python zoom_dl.py delete --id 12345678 --id 87654321
```

Permanently delete (with confirmation):
```bash
python zoom_dl.py delete --id 12345678 --permanent
```

Skip confirmation prompt:
```bash
python zoom_dl.py delete --id 12345678 --permanent --yes
```

### Manage Trash

List recordings in trash:
```bash
python zoom_dl.py trash list
```

With details:
```bash
python zoom_dl.py trash list --details --summary
```

Recover recordings from trash:
```bash
python zoom_dl.py trash recover --uuid "uuid1" --uuid "uuid2"
```

## Advanced Examples

### Download Last Year's Team Meetings
```bash
python zoom_dl.py download \
  --from 2025-01-01 \
  --to 2025-12-31 \
  --search "team meeting" \
  --type video \
  --type transcript \
  --workers 5
```

### Export All Recordings to CSV
```bash
python zoom_dl.py list \
  --from 2020-01-01 \
  --export csv \
  --export-file all-recordings.csv
```

### Download Specific User's Recordings
```bash
python zoom_dl.py download \
  --account john.doe@company.com \
  --from 2025-01-01 \
  --pattern "{year}/{month}/{title}" \
  --workers 3
```

### Backup All Recordings
```bash
python zoom_dl.py download \
  --from 2020-01-01 \
  --to 2026-12-31 \
  --type all \
  --dir /backup/zoom-recordings \
  --workers 5
```

## Verbose Mode

Add `--verbose` to any command for detailed debug output:
```bash
python zoom_dl.py --verbose list
python zoom_dl.py --verbose download --from 2025-01-01
```

Logs are automatically saved to `zoom-recorder_YYYYMMDD.log`

## Download State Management

The tool automatically tracks download progress in `download_state.json`:
- Completed downloads (won't re-download)
- Failed downloads (can retry later)
- Pending downloads

This allows you to:
- Resume interrupted downloads
- Track download history
- Retry failed downloads

## Troubleshooting

### Authentication Errors

**Error:** `Failed to authenticate with Zoom`

**Solution:** 
- Verify your credentials in `zoom-config.json`
- Ensure your Server-to-Server OAuth app has the required scopes
- Check that the app is activated in Zoom Marketplace

### Rate Limiting

**Error:** `Rate limited, waiting X seconds...`

**Solution:** The tool automatically handles rate limits. Just wait - it will retry automatically.

### Date Range Too Large

If downloads are slow with large date ranges, the Zoom API requires splitting queries into 29-day chunks. This is a Zoom limitation, not a tool limitation.

**Tip:** For faster results, use narrower date ranges:
```bash
# Slow (splits into many chunks)
python zoom_dl.py list --from 2020-01-01

# Faster (fewer chunks)
python zoom_dl.py list --from 2025-01-01
```

### Missing Recordings

If you expect more recordings:
- Check the date range (default is last 90 days)
- Verify the account filter isn't too restrictive
- Use `--verbose` to see detailed API responses

## File Types

The tool can download the following file types:

| Type | Extension | Description |
|------|-----------|-------------|
| `video` | MP4, M4V | Video recording |
| `audio` | M4A, MP3 | Audio-only recording |
| `transcript` | VTT | Transcript file |
| `chat` | TXT | Chat messages |
| `timeline` | JSON | Timeline file |

## Performance Tips

1. **Use parallel downloads** for large batches:
```bash
   --workers 5
```

2. **Filter early** to reduce processing:
```bash
   --account specific-user --from recent-date
```

3. **Skip existing files** (enabled by default):
```bash
   --skip-existing  # or in config: "skip_existing": true
```

4. **Use dry-run** to preview before downloading:
```bash
   --dry-run
```

## License

This project is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0).

See [LICENSE](LICENSE) for full terms.

**Key Points:**
- ✅ Free to use, modify, and distribute
- ✅ Must disclose source code for modified versions
- ✅ Network use triggers disclosure requirements (AGPL)
- ✅ Must maintain open license for derivatives

**Note:** This tool is not affiliated with or endorsed by Zoom Video Communications, Inc.