#!/usr/bin/env python3
"""
Zoom Recording Manager - Professional CLI for managing Zoom cloud recordings
Version: 2.0.0
"""

import argparse
import base64
import csv
import json
import logging
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, asdict, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, List, Dict, Any, Callable
from urllib.parse import quote

import requests
from tqdm import tqdm


# ============================================================================
# Configuration & Data Classes
# ============================================================================

@dataclass
class Config:
    """Configuration for Zoom API and download settings"""
    account_id: str
    client_id: str
    client_secret: str
    download_dir: str = "."
    naming_pattern: str = "{account}/{date}/{title}"
    date_format: str = "%Y-%m-%d"
    skip_existing: bool = True
    max_retries: int = 3
    max_workers: int = 3
    
    @classmethod
    def from_file(cls, path: str = "zoom-config.json"):
        """Load configuration from JSON file"""
        if not os.path.exists(path):
            logger.error(f"Configuration file not found: {path}")
            print(f"\n{Colors.RED}Configuration file not found: {path}{Colors.END}")
            print("\nPlease create a zoom-config.json file with your Zoom OAuth credentials:")
            print(json.dumps({
                "account_id": "YOUR_ACCOUNT_ID",
                "client_id": "YOUR_CLIENT_ID",
                "client_secret": "YOUR_CLIENT_SECRET",
                "download_dir": ".",
                "naming_pattern": "{account}/{date}/{title}",
                "skip_existing": True,
                "max_retries": 3,
                "max_workers": 3
            }, indent=2))
            sys.exit(1)
        
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            # Validate required fields
            required = ['account_id', 'client_id', 'client_secret']
            missing = [f for f in required if f not in data]
            if missing:
                raise ValueError(f"Missing required fields: {', '.join(missing)}")
            
            logger.info(f"Configuration loaded from {path}")
            return cls(**data)
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in config file: {e}")
            print(f"{Colors.RED}Error: Invalid JSON in configuration file{Colors.END}")
            sys.exit(1)
        except Exception as e:
            logger.error(f"Error loading config: {e}")
            print(f"{Colors.RED}Error loading configuration: {e}{Colors.END}")
            sys.exit(1)
    
    def save(self, path: str = "zoom-config.json"):
        """Save configuration to JSON file"""
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(asdict(self), f, indent=2)
            logger.info(f"Configuration saved to {path}")
        except Exception as e:
            logger.error(f"Error saving config: {e}")
            raise


@dataclass
class DownloadState:
    """State tracking for downloads"""
    pending: List[str] = field(default_factory=list)
    completed: List[str] = field(default_factory=list)
    failed: List[Dict[str, Any]] = field(default_factory=list)
    
    @classmethod
    def load(cls, path: str = "download_state.json"):
        """Load download state from file"""
        if not os.path.exists(path):
            return cls()
        
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return cls(**data)
        except Exception as e:
            logger.warning(f"Could not load download state: {e}")
            return cls()
    
    def save(self, path: str = "download_state.json"):
        """Save download state to file"""
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(asdict(self), f, indent=2)
        except Exception as e:
            logger.error(f"Error saving download state: {e}")


# ============================================================================
# Utility Classes
# ============================================================================

class Colors:
    """ANSI color codes for terminal output"""
    PURPLE = "\033[95m"
    CYAN = "\033[96m"
    DARK_CYAN = "\033[36m"
    BLUE = "\033[94m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    BOLD = "\033[1m"
    UNDERLINE = "\033[4m"
    END = "\033[0m"


class FileNamer:
    """Generate file paths based on naming patterns"""
    
    @staticmethod
    def sanitize(text: str, max_length: int = 200) -> str:
        """Remove invalid characters and limit length"""
        # Remove invalid characters
        sanitized = re.sub(r'[<>:"/\\|?*\x00-\x1F]', '', text)
        # Remove leading/trailing spaces and dots
        sanitized = sanitized.strip('. ')
        # Limit length
        if len(sanitized) > max_length:
            sanitized = sanitized[:max_length].strip()
        return sanitized
    
    @staticmethod
    def generate_path(
        recording: Dict[str, Any],
        file_info: Dict[str, Any],
        pattern: str,
        base_dir: str,
        date_format: str = "%Y-%m-%d"
    ) -> Path:
        """Generate file path based on pattern"""
        # Extract account name from email
        email = recording.get("host_email", "unknown")
        account = email.split("@")[0] if "@" in email else email
        
        # Parse date
        start_time = datetime.fromisoformat(recording["start_time"].replace("Z", "+00:00"))
        date = start_time.strftime(date_format)
        
        # Sanitize title
        title = FileNamer.sanitize(recording.get("topic", "untitled"))
        
        # Get file info
        recording_type = file_info.get("recording_type", "unknown")
        file_extension = file_info.get("file_extension", "bin").lower()
        recording_id = file_info.get("id", "")
        
        # Format pattern for directory
        dir_path = pattern.format(
            account=FileNamer.sanitize(account),
            email=FileNamer.sanitize(email),
            date=date,
            title=title,
            year=start_time.year,
            month=f"{start_time.month:02d}",
            day=f"{start_time.day:02d}",
            id=recording.get("id", ""),
            uuid=recording.get("uuid", "")
        )
        
        # Create filename
        filename = f"{title}_{recording_type}_{recording_id}.{file_extension}"
        filename = FileNamer.sanitize(filename)
        
        return Path(base_dir) / dir_path / filename


class RecordingFilter:
    """Filter recordings based on various criteria"""
    
    @staticmethod
    def filter_recordings(
        recordings: List[Dict[str, Any]],
        search_term: Optional[str] = None,
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
        min_duration: Optional[int] = None,
        account_filter: Optional[str] = None,
        meeting_ids: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """Apply filters to recordings list"""
        filtered = recordings
        
        if meeting_ids:
            filtered = [r for r in filtered if str(r.get("id", "")) in meeting_ids or r.get("uuid", "") in meeting_ids]
            logger.debug(f"Filtered by meeting IDs: {len(filtered)} recordings")
        
        if search_term:
            pattern = re.compile(search_term, re.IGNORECASE)
            filtered = [r for r in filtered if pattern.search(r.get("topic", ""))]
            logger.debug(f"Filtered by search term '{search_term}': {len(filtered)} recordings")
        
        if from_date:
            filtered = [
                r for r in filtered 
                if datetime.fromisoformat(r["start_time"].replace("Z", "+00:00")) >= from_date
            ]
            logger.debug(f"Filtered by from_date: {len(filtered)} recordings")
        
        if to_date:
            filtered = [
                r for r in filtered
                if datetime.fromisoformat(r["start_time"].replace("Z", "+00:00")) <= to_date
            ]
            logger.debug(f"Filtered by to_date: {len(filtered)} recordings")
        
        if min_duration:
            filtered = [r for r in filtered if r.get("duration", 0) >= min_duration]
            logger.debug(f"Filtered by min_duration: {len(filtered)} recordings")
        
        if account_filter:
            filtered = [r for r in filtered if account_filter.lower() in r.get("host_email", "").lower()]
            logger.debug(f"Filtered by account: {len(filtered)} recordings")
        
        return filtered
    
    @staticmethod
    def filter_files(
        files: List[Dict[str, Any]],
        file_types: Optional[List[str]] = None,
        min_size_mb: Optional[float] = None,
        max_size_mb: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """Filter recording files by type and size"""
        filtered = files
        
        if file_types and "all" not in file_types:
            type_map = {
                "video": ["MP4", "M4V"],
                "audio": ["M4A", "MP3"],
                "transcript": ["TRANSCRIPT"],
                "chat": ["CHAT"],
                "timeline": ["TIMELINE"]
            }
            
            allowed_types = []
            for ft in file_types:
                allowed_types.extend(type_map.get(ft.lower(), []))
            
            if allowed_types:
                filtered = [f for f in filtered if f.get("file_type", "") in allowed_types]
                logger.debug(f"Filtered by file types {file_types}: {len(filtered)} files")
        
        if min_size_mb is not None:
            min_bytes = min_size_mb * 1024 * 1024
            filtered = [f for f in filtered if f.get("file_size", 0) >= min_bytes]
            logger.debug(f"Filtered by min size {min_size_mb}MB: {len(filtered)} files")
        
        if max_size_mb is not None:
            max_bytes = max_size_mb * 1024 * 1024
            filtered = [f for f in filtered if f.get("file_size", 0) <= max_bytes]
            logger.debug(f"Filtered by max size {max_size_mb}MB: {len(filtered)} files")
        
        return filtered


# ============================================================================
# Zoom API Client
# ============================================================================

class ZoomAPI:
    """Zoom API client for managing recordings"""
    
    BASE_URL = "https://api.zoom.us/v2"
    
    def __init__(self, config: Config):
        self.config = config
        self.access_token = None
        self.token_expires_at = None
        self.PAGE_SIZE = 300
        self._authenticate()
    
    def _authenticate(self):
        """Authenticate with Zoom Server-to-Server OAuth"""
        logger.info("Authenticating with Zoom API...")
        
        data = {
            'grant_type': 'account_credentials',
            'account_id': self.config.account_id
        }
        
        # Debug: Print what we're sending
        logger.debug(f"Account ID: {self.config.account_id}")
        logger.debug(f"Client ID: {self.config.client_id}")
        logger.debug(f"Client Secret: {'*' * len(self.config.client_secret)}")
        logger.debug(f"Data: {data}")
        
        try:
            # EXACT pattern from working code - NO headers, NO timeout initially
            response = requests.post(
                'https://api.zoom.us/oauth/token',
                auth=(self.config.client_id, self.config.client_secret),
                data=data
            )
            
            # Debug: Print response before parsing
            logger.debug(f"Response status: {response.status_code}")
            logger.debug(f"Response headers: {dict(response.headers)}")
            logger.debug(f"Response body: {response.text}")
            
            # Parse JSON
            response_json = response.json()
            
            # Check for access token
            if 'access_token' not in response_json:
                raise Exception(f'Unable to fetch access token: {response_json.get("reason", "Unknown error")} - verify your credentials.')
            
            self.access_token = response_json['access_token']
            expires_in = response_json.get('expires_in', 3600)
            self.token_expires_at = time.time() + expires_in - 300
            
            logger.info("Authentication successful")
            logger.debug(f"Access token expires in {expires_in} seconds")
            
        except Exception as e:
            logger.error(f"Authentication failed: {e}")
            raise Exception(f"Failed to authenticate with Zoom: {e}")
    
    def _ensure_authenticated(self):
        """Ensure we have a valid access token"""
        if not self.access_token or time.time() >= self.token_expires_at:
            logger.info("Access token expired, re-authenticating...")
            self._authenticate()
    
    @property
    def headers(self):
        """Return authorization headers"""
        self._ensure_authenticated()
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json"
        }
    
    def _get_with_retry(self, url: str, params: Dict = None) -> requests.Response:
        """Make GET request with automatic token refresh on 401"""
        max_retries = self.config.max_retries
        
        for attempt in range(max_retries):
            try:
                response = requests.get(url, headers=self.headers, params=params, timeout=30)
                
                # Handle 401 - token might be expired
                if response.status_code == 401:
                    logger.warning("Got 401, refreshing token...")
                    self._authenticate()
                    continue
                
                # Handle 429 - rate limit
                if response.status_code == 429:
                    retry_after = int(response.headers.get('Retry-After', 5))
                    logger.warning(f"Rate limited, waiting {retry_after} seconds...")
                    time.sleep(retry_after)
                    continue
                
                response.raise_for_status()
                return response
                
            except requests.exceptions.RequestException as e:
                logger.error(f"Request error (attempt {attempt + 1}/{max_retries}): {e}")
                if attempt < max_retries - 1:
                    wait = 2 ** attempt
                    time.sleep(wait)
                    continue
                raise
        
        raise Exception(f"Failed after {max_retries} attempts")
    
    def _paginate(self, url: str, params: Dict = None) -> List[Dict[str, Any]]:
        """Handle pagination with next_page_token"""
        if params is None:
            params = {}
        
        params['page_size'] = self.PAGE_SIZE
        
        results = []
        next_page_token = None
        
        while True:
            if next_page_token:
                params['next_page_token'] = next_page_token
            
            response = self._get_with_retry(url, params)
            data = response.json()
            
            # Get the items key (could be 'users' or 'meetings' depending on endpoint)
            items_key = None
            for key in ['users', 'meetings']:
                if key in data:
                    items_key = key
                    break
            
            if items_key:
                results.extend(data[items_key])
            
            # Check for next page
            next_page_token = data.get('next_page_token')
            if not next_page_token:
                break
        
        return results
    
    def get_users(self) -> List[Dict[str, Any]]:
        """Get all users in the account"""
        logger.info("Fetching users...")
        
        # FIXED: Use proper pagination with next_page_token
        active_url = f"{self.BASE_URL}/users"
        active_params = {"status": "active"}
        
        inactive_url = f"{self.BASE_URL}/users"
        inactive_params = {"status": "inactive"}
        
        users = []
        users.extend(self._paginate(active_url, active_params))
        users.extend(self._paginate(inactive_url, inactive_params))
        
        logger.info(f"Found {len(users)} users")
        return users
    
    def get_recordings(
        self,
        user_id: str,
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
        trash: bool = False
    ) -> List[Dict[str, Any]]:
        """Get recordings for a specific user"""
        from datetime import timezone
        
        logger.debug(f"Fetching recordings for user {user_id}")
        recordings = []
        
        # FIXED: Make defaults timezone-aware
        if not from_date:
            from_date = datetime.now(timezone.utc) - timedelta(days=90)  # 3 months
        if not to_date:
            to_date = datetime.now(timezone.utc)
        
        # Split into 29-day chunks (Zoom API hard limit)
        current = from_date
        delta = timedelta(days=29)
        
        while current < to_date:
            chunk_end = min(current + delta, to_date)
            
            url = f"{self.BASE_URL}/users/{user_id}/recordings"
            params = {
                "from": current.strftime("%Y-%m-%d"),
                "to": chunk_end.strftime("%Y-%m-%d"),
                "trash": str(trash).lower()
            }
            
            try:
                chunk_recordings = self._paginate(url, params)
                recordings.extend(chunk_recordings)
                if chunk_recordings:
                    logger.info(f"Found {len(chunk_recordings)} recordings from {current.date()} to {chunk_end.date()}")
            except Exception as e:
                logger.warning(f"Error fetching recordings for {user_id} from {current.date()}: {e}")
            
            current = chunk_end + timedelta(days=1)
        
        return recordings
    
    def get_recording_details(self, meeting_id: str) -> Dict[str, Any]:
        """Get detailed recording information for a meeting"""
        logger.debug(f"Fetching recording details for meeting {meeting_id}")
        
        # FIXED: Double encode the meeting ID
        encoded_id = quote(quote(str(meeting_id), safe=''), safe='')
        url = f"{self.BASE_URL}/meetings/{encoded_id}/recordings"
        
        response = self._get_with_retry(url)
        return response.json()
    
    def delete_recording(self, meeting_id: str, permanent: bool = False):
        """Delete a meeting recording"""
        action = "delete" if permanent else "trash"
        logger.info(f"{'Permanently deleting' if permanent else 'Moving to trash'} recording {meeting_id}")
        
        # FIXED: Double encode
        encoded_id = quote(quote(str(meeting_id), safe=''), safe='')
        url = f"{self.BASE_URL}/meetings/{encoded_id}/recordings"
        params = {"action": action}
        
        for attempt in range(self.config.max_retries):
            try:
                response = requests.delete(url, headers=self.headers, params=params, timeout=30)
                
                if response.status_code == 401:
                    self._authenticate()
                    continue
                
                response.raise_for_status()
                return
            except requests.exceptions.RequestException as e:
                if attempt < self.config.max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise
    
    def recover_recording(self, meeting_uuid: str):
        """Recover a recording from trash"""
        logger.info(f"Recovering recording {meeting_uuid}")
        
        # FIXED: Double encode
        encoded_uuid = quote(quote(meeting_uuid, safe=''), safe='')
        url = f"{self.BASE_URL}/meetings/{encoded_uuid}/recordings/status"
        data = {"action": "recover"}
        
        for attempt in range(self.config.max_retries):
            try:
                response = requests.put(url, headers=self.headers, json=data, timeout=30)
                
                if response.status_code == 401:
                    self._authenticate()
                    continue
                
                response.raise_for_status()
                return
            except requests.exceptions.RequestException as e:
                if attempt < self.config.max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise
    
    def download_file(
        self,
        url: str,
        filepath: Path,
        progress_callback: Optional[Callable] = None
    ):
        """Download a recording file"""
        # FIXED: Ensure token is fresh
        self._ensure_authenticated()
        download_url = f"{url}?access_token={self.access_token}"
        
        max_retries = self.config.max_retries
        
        for attempt in range(max_retries):
            try:
                response = requests.get(download_url, stream=True, timeout=60)
                response.raise_for_status()
                
                total_size = int(response.headers.get('content-length', 0))
                block_size = 8192
                downloaded = 0
                
                filepath.parent.mkdir(parents=True, exist_ok=True)
                
                with open(filepath, 'wb') as f:
                    for chunk in response.iter_content(block_size):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            if progress_callback:
                                progress_callback(downloaded, total_size)
                
                return
            except Exception as e:
                logger.error(f"Download error (attempt {attempt + 1}/{max_retries}): {e}")
                if filepath.exists():
                    filepath.unlink()  # Delete partial download
                if attempt < max_retries - 1:
                    wait = 2 ** attempt
                    logger.info(f"Retrying in {wait} seconds...")
                    time.sleep(wait)
                else:
                    raise


# ============================================================================
# Main Manager Class
# ============================================================================

class ZoomRecordingManager:
    """Main manager class for the CLI application"""
    
    def __init__(self, config: Config):
        self.config = config
        self.api = ZoomAPI(config)
        self.download_state = DownloadState.load()
    
    def validate_config(self) -> bool:
        """Test credentials and access"""
        try:
            print(f"{Colors.CYAN}Validating configuration...{Colors.END}")
            
            # Test authentication
            self.api._authenticate()
            print(f"{Colors.GREEN}✓ Authentication successful{Colors.END}")
            
            # Test user access
            users = self.api.get_users()
            print(f"{Colors.GREEN}✓ Access to {len(users)} user(s){Colors.END}")
            
            # Show users
            if users:
                print(f"\n{Colors.BOLD}Available users:{Colors.END}")
                for user in users[:5]:  # Show first 5
                    email = user.get('email', 'N/A')
                    name = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip()
                    print(f"  • {name} ({email})")
                if len(users) > 5:
                    print(f"  ... and {len(users) - 5} more")
            
            return True
        except Exception as e:
            print(f"{Colors.RED}✗ Configuration validation failed: {e}{Colors.END}")
            logger.error(f"Validation failed: {e}", exc_info=True)
            return False
    
    def get_all_recordings(
        self,
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
        account_filter: Optional[str] = None,
        trash: bool = False,
        show_progress: bool = True
    ) -> List[Dict[str, Any]]:
        """Fetch recordings from all users"""
        from datetime import timezone
        
        # Make defaults timezone-aware
        if not from_date:
            from_date = datetime.now(timezone.utc) - timedelta(days=90)  # 3 months
        if not to_date:
            to_date = datetime.now(timezone.utc)
        
        days_range = (to_date - from_date).days
        print(f"{Colors.CYAN}Searching for recordings from {from_date.strftime('%Y-%m-%d')} to {to_date.strftime('%Y-%m-%d')} ({days_range} days)...{Colors.END}\n")
        
        logger.info(f"Fetching all recordings from {from_date.date()} to {to_date.date()}")
        
        users = self.api.get_users()
        
        if account_filter:
            users = [u for u in users if account_filter.lower() in u.get('email', '').lower()]
        
        all_recordings = []
        
        if show_progress:
            users_iter = tqdm(users, desc="Fetching recordings", unit="user")
        else:
            users_iter = users
        
        for user in users_iter:
            email = user["email"]
            user_id = user["id"]
            
            try:
                recordings = self.api.get_recordings(user_id, from_date, to_date, trash=trash)
                
                for recording in recordings:
                    recording["host_email"] = email
                    # Properly combine first and last name
                    first = user.get('first_name', '').strip()
                    last = user.get('last_name', '').strip()
                    recording["host_name"] = f"{first} {last}".strip()
                
                all_recordings.extend(recordings)
                
                if show_progress:
                    users_iter.set_postfix({"found": len(all_recordings)})
            except Exception as e:
                logger.error(f"Error fetching recordings for {email}: {e}")
                if show_progress:
                    tqdm.write(f"{Colors.YELLOW}Warning: Could not fetch recordings for {email}{Colors.END}")
        
        logger.info(f"Found {len(all_recordings)} total recordings")
        return all_recordings
    
    def list_recordings(
        self,
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
        search_term: Optional[str] = None,
        account_filter: Optional[str] = None,
        meeting_ids: Optional[List[str]] = None,
        min_duration: Optional[int] = None,
        show_details: bool = False,
        show_summary: bool = False,
        export_format: Optional[str] = None,
        export_file: Optional[str] = None,
        trash: bool = False
    ) -> List[Dict[str, Any]]:
        """List recordings with filtering and export options"""
        
        # Fetch recordings
        all_recordings = self.get_all_recordings(from_date, to_date, account_filter, trash=trash)
        
        # Apply filters
        filtered = RecordingFilter.filter_recordings(
            all_recordings,
            search_term=search_term,
            from_date=from_date,
            to_date=to_date,
            min_duration=min_duration,
            account_filter=account_filter,
            meeting_ids=meeting_ids
        )
        
        # Display recordings
        print(f"\n{Colors.BOLD}{'=' * 80}{Colors.END}")
        print(f"{Colors.BOLD}Found {len(filtered)} recording(s){Colors.END}")
        print(f"{Colors.BOLD}{'=' * 80}{Colors.END}\n")
        
        for idx, recording in enumerate(filtered, 1):
            start_time = datetime.fromisoformat(recording["start_time"].replace("Z", "+00:00"))
            duration_min = recording.get("duration", 0)
            
            # Show both name and email
            host_name = recording.get('host_name', '')
            host_email = recording.get('host_email', 'N/A')
            
            if host_name:
                host_display = f"{host_name} <{host_email}>"
            else:
                host_display = host_email
            
            print(f"{Colors.CYAN}{idx}. {recording['topic']}{Colors.END}")
            print(f"   Host: {host_display}")  # FIXED: Show name + email
            print(f"   Date: {start_time.strftime('%Y-%m-%d %H:%M')} UTC")
            print(f"   Duration: {duration_min} minutes ({duration_min/60:.1f} hours)")
            print(f"   Meeting ID: {recording['id']}")
            print(f"   UUID: {recording.get('uuid', 'N/A')}")
            
            if show_details:
                recording_count = recording.get("recording_count", 0)
                total_size = recording.get("total_size", 0)
                print(f"   Files: {recording_count}")
                print(f"   Total Size: {total_size / (1024**3):.2f} GB")
                
                if "recording_files" in recording:
                    for file in recording.get("recording_files", []):
                        file_type = file.get("file_type", "Unknown")
                        file_size = file.get("file_size", 0) / (1024 * 1024)
                        status = file.get("status", "N/A")
                        print(f"      • {file_type}: {file_size:.2f} MB (status: {status})")
            
            print(f"{Colors.BOLD}{'-' * 80}{Colors.END}")
        
        # Show summary
        if show_summary:
            self._show_summary(filtered)
        
        # Export if requested
        if export_format:
            self.export_recordings(filtered, export_format, export_file)
        
        return filtered
    
    def _show_summary(self, recordings: List[Dict[str, Any]]):
        """Display summary statistics"""
        if not recordings:
            return
        
        total_duration = sum(r.get('duration', 0) for r in recordings)
        total_size = sum(r.get('total_size', 0) for r in recordings)
        
        dates = [datetime.fromisoformat(r["start_time"].replace("Z", "+00:00")) for r in recordings]
        min_date = min(dates).strftime("%Y-%m-%d")
        max_date = max(dates).strftime("%Y-%m-%d")
        
        hosts = set(r.get("host_email", "unknown") for r in recordings)
        
        print(f"\n{Colors.BOLD}{'=' * 80}{Colors.END}")
        print(f"{Colors.BOLD}SUMMARY{Colors.END}")
        print(f"{Colors.BOLD}{'=' * 80}{Colors.END}")
        print(f"Total Recordings: {len(recordings)}")
        print(f"Total Duration: {total_duration} minutes ({total_duration/60:.1f} hours)")
        print(f"Total Size: {total_size / (1024**3):.2f} GB")
        print(f"Date Range: {min_date} to {max_date}")
        print(f"Unique Hosts: {len(hosts)}")
        
        # Top hosts
        from collections import Counter
        host_counts = Counter(r.get("host_email", "unknown") for r in recordings)
        print(f"\n{Colors.BOLD}Top Hosts:{Colors.END}")
        for host, count in host_counts.most_common(5):
            print(f"  • {host}: {count} recordings")
        
        print(f"{Colors.BOLD}{'=' * 80}{Colors.END}\n")
    
    def export_recordings(
        self,
        recordings: List[Dict[str, Any]],
        format: str = "csv",
        output_file: Optional[str] = None
    ):
        """Export recordings to CSV or JSON"""
        if not output_file:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_file = f"recordings_{timestamp}.{format}"
        
        logger.info(f"Exporting {len(recordings)} recordings to {output_file}")
        
        try:
            if format == "csv":
                with open(output_file, 'w', newline='', encoding='utf-8') as f:
                    writer = csv.DictWriter(f, fieldnames=[
                        'id', 'uuid', 'topic', 'host_email', 'host_name',
                        'start_time', 'duration', 'recording_count', 'total_size'
                    ])
                    writer.writeheader()
                    
                    for r in recordings:
                        writer.writerow({
                            'id': r.get('id', ''),
                            'uuid': r.get('uuid', ''),
                            'topic': r.get('topic', ''),
                            'host_email': r.get('host_email', ''),
                            'host_name': r.get('host_name', ''),
                            'start_time': r.get('start_time', ''),
                            'duration': r.get('duration', 0),
                            'recording_count': r.get('recording_count', 0),
                            'total_size': r.get('total_size', 0)
                        })
            
            elif format == "json":
                with open(output_file, 'w', encoding='utf-8') as f:
                    json.dump(recordings, f, indent=2, default=str)
            
            print(f"{Colors.GREEN}✓ Exported to {output_file}{Colors.END}")
            logger.info(f"Export completed: {output_file}")
        
        except Exception as e:
            print(f"{Colors.RED}✗ Export failed: {e}{Colors.END}")
            logger.error(f"Export error: {e}", exc_info=True)
    
    def download_recordings(
        self,
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
        search_term: Optional[str] = None,
        account_filter: Optional[str] = None,
        meeting_ids: Optional[List[str]] = None,
        file_types: Optional[List[str]] = None,
        min_size_mb: Optional[float] = None,
        max_size_mb: Optional[float] = None,
        dry_run: bool = False,
        interactive: bool = False
    ):
        """Download recordings with all filtering options"""
        
        # Fetch recordings
        all_recordings = self.get_all_recordings(from_date, to_date, account_filter)
        
        # Apply recording-level filters
        filtered = RecordingFilter.filter_recordings(
            all_recordings,
            search_term=search_term,
            from_date=from_date,
            to_date=to_date,
            account_filter=account_filter,
            meeting_ids=meeting_ids
        )
        
        if not filtered:
            print(f"{Colors.YELLOW}No recordings found matching criteria{Colors.END}")
            return
        
        # Interactive selection
        if interactive:
            filtered = self._select_recordings_interactive(filtered)
            if not filtered:
                print("No recordings selected")
                return
        
        print(f"\n{Colors.BOLD}Processing {len(filtered)} recording(s)...{Colors.END}\n")
        
        if dry_run:
            print(f"{Colors.YELLOW}DRY RUN MODE - No files will be downloaded{Colors.END}\n")
        
        # Process recordings
        if self.config.max_workers > 1:
            self._download_parallel(filtered, file_types, min_size_mb, max_size_mb, dry_run)
        else:
            self._download_sequential(filtered, file_types, min_size_mb, max_size_mb, dry_run)
        
        # Save state
        self.download_state.save()
        
        print(f"\n{Colors.GREEN}✓ Download process completed{Colors.END}")
        print(f"Completed: {len(self.download_state.completed)}")
        print(f"Failed: {len(self.download_state.failed)}")
    
    def _select_recordings_interactive(self, recordings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Let user select recordings interactively"""
        print(f"\n{Colors.BOLD}Select recordings to download:{Colors.END}")
        print("Enter numbers separated by commas, ranges (e.g., 1-5), or 'all'\n")
        
        for idx, r in enumerate(recordings, 1):
            start_time = datetime.fromisoformat(r["start_time"].replace("Z", "+00:00"))
            print(f"{idx}. {r['topic']} ({start_time.strftime('%Y-%m-%d')}) - {r.get('host_email', 'N/A')}")
        
        while True:
            selection = input(f"\n{Colors.CYAN}Your selection:{Colors.END} ").strip()
            
            if not selection:
                return []
            
            if selection.lower() == 'all':
                return recordings
            
            try:
                indices = set()
                for part in selection.split(','):
                    part = part.strip()
                    if '-' in part:
                        start, end = part.split('-')
                        indices.update(range(int(start), int(end) + 1))
                    else:
                        indices.add(int(part))
                
                selected = [recordings[i - 1] for i in sorted(indices) if 1 <= i <= len(recordings)]
                
                if selected:
                    print(f"{Colors.GREEN}Selected {len(selected)} recording(s){Colors.END}")
                    return selected
                else:
                    print(f"{Colors.RED}No valid selections{Colors.END}")
            except (ValueError, IndexError) as e:
                print(f"{Colors.RED}Invalid selection. Please try again.{Colors.END}")
    
    def _download_sequential(
        self,
        recordings: List[Dict[str, Any]],
        file_types: Optional[List[str]],
        min_size_mb: Optional[float],
        max_size_mb: Optional[float],
        dry_run: bool
    ):
        """Download recordings sequentially"""
        for idx, recording in enumerate(recordings, 1):
            print(f"\n{Colors.BOLD}[{idx}/{len(recordings)}] {recording['topic']}{Colors.END}")
            self._download_recording(recording, file_types, min_size_mb, max_size_mb, dry_run)
    
    def _download_parallel(
        self,
        recordings: List[Dict[str, Any]],
        file_types: Optional[List[str]],
        min_size_mb: Optional[float],
        max_size_mb: Optional[float],
        dry_run: bool
    ):
        """Download recordings in parallel"""
        with ThreadPoolExecutor(max_workers=self.config.max_workers) as executor:
            futures = {}
            
            for idx, recording in enumerate(recordings, 1):
                future = executor.submit(
                    self._download_recording,
                    recording, file_types, min_size_mb, max_size_mb, dry_run
                )
                futures[future] = (idx, recording)
            
            with tqdm(total=len(recordings), desc="Downloading", unit="recording") as pbar:
                for future in as_completed(futures):
                    idx, recording = futures[future]
                    try:
                        future.result()
                        pbar.update(1)
                    except Exception as e:
                        logger.error(f"Error downloading {recording['topic']}: {e}")
                        pbar.update(1)
    
    def _download_recording(
        self,
        recording: Dict[str, Any],
        file_types: Optional[List[str]],
        min_size_mb: Optional[float],
        max_size_mb: Optional[float],
        dry_run: bool
    ):
        """Download a single recording"""
        meeting_id = recording["uuid"]
        
        # Check if already completed
        if meeting_id in self.download_state.completed:
            logger.debug(f"Recording {meeting_id} already completed, skipping")
            return
        
        try:
            # Get detailed recording info
            details = self.api.get_recording_details(meeting_id)
            recording_files = details.get("recording_files", [])
            
            # Filter files
            filtered_files = RecordingFilter.filter_files(
                recording_files,
                file_types=file_types,
                min_size_mb=min_size_mb,
                max_size_mb=max_size_mb
            )
            
            if not filtered_files:
                logger.debug(f"No files match filters for {recording['topic']}")
                return
            
            # Download each file
            for file in filtered_files:
                file_type = file.get("file_type", "")
                download_url = file.get("download_url", "")
                
                if not download_url:
                    logger.warning(f"No download URL for {file_type} in {recording['topic']}")
                    continue
                
                # Generate file path
                filepath = FileNamer.generate_path(
                    recording,
                    file,
                    self.config.naming_pattern,
                    self.config.download_dir,
                    self.config.date_format
                )
                
                # Check if file exists
                if self.config.skip_existing and filepath.exists():
                    file_size = filepath.stat().st_size
                    expected_size = file.get("file_size", 0)
                    
                    if file_size == expected_size or (expected_size == 0 and file_size > 0):
                        logger.info(f"File exists: {filepath}")
                        print(f"   ⊘ {file_type} already exists, skipping")
                        continue
                
                if dry_run:
                    size_mb = file.get("file_size", 0) / (1024 * 1024)
                    print(f"   [DRY RUN] Would download {file_type} ({size_mb:.1f} MB) -> {filepath}")
                    continue
                
                print(f"   Downloading {file_type} -> {filepath.name}")
                
                try:
                    # Download with progress
                    with tqdm(total=file.get("file_size", 0), unit='B', unit_scale=True, leave=False) as pbar:
                        self.api.download_file(
                            download_url,
                            filepath,
                            progress_callback=lambda d, t: pbar.update(d - pbar.n)
                        )
                    
                    print(f"   {Colors.GREEN}✓ Downloaded successfully{Colors.END}")
                    logger.info(f"Downloaded: {filepath}")
                
                except Exception as e:
                    print(f"   {Colors.RED}✗ Error: {e}{Colors.END}")
                    logger.error(f"Download failed for {filepath}: {e}", exc_info=True)
                    self.download_state.failed.append({
                        "meeting_id": meeting_id,
                        "file_type": file_type,
                        "error": str(e),
                        "timestamp": datetime.now().isoformat()
                    })
            
            # Mark as completed
            if not dry_run:
                self.download_state.completed.append(meeting_id)
        
        except Exception as e:
            logger.error(f"Error processing recording {meeting_id}: {e}", exc_info=True)
            self.download_state.failed.append({
                "meeting_id": meeting_id,
                "error": str(e),
                "timestamp": datetime.now().isoformat()
            })
    
    def delete_recordings(
        self,
        meeting_ids: List[str],
        permanent: bool = False,
        confirm: bool = True
    ):
        """Delete recordings by meeting ID"""
        action = "permanently delete" if permanent else "move to trash"
        
        print(f"\n{Colors.BOLD}You are about to {action} {len(meeting_ids)} recording(s){Colors.END}")
        
        if confirm:
            response = input(f"{Colors.YELLOW}Type 'yes' to confirm:{Colors.END} ")
            if response.lower() != "yes":
                print("Cancelled")
                return
        
        print()
        for idx, meeting_id in enumerate(meeting_ids, 1):
            try:
                self.api.delete_recording(meeting_id, permanent)
                print(f"{Colors.GREEN}✓ [{idx}/{len(meeting_ids)}] Deleted {meeting_id}{Colors.END}")
            except Exception as e:
                print(f"{Colors.RED}✗ [{idx}/{len(meeting_ids)}] Error deleting {meeting_id}: {e}{Colors.END}")
                logger.error(f"Delete error for {meeting_id}: {e}", exc_info=True)
    
    def recover_recordings(self, meeting_uuids: List[str]):
        """Recover recordings from trash"""
        print(f"\n{Colors.BOLD}Recovering {len(meeting_uuids)} recording(s) from trash{Colors.END}\n")
        
        for idx, uuid in enumerate(meeting_uuids, 1):
            try:
                self.api.recover_recording(uuid)
                print(f"{Colors.GREEN}✓ [{idx}/{len(meeting_uuids)}] Recovered {uuid}{Colors.END}")
            except Exception as e:
                print(f"{Colors.RED}✗ [{idx}/{len(meeting_uuids)}] Error recovering {uuid}: {e}{Colors.END}")
                logger.error(f"Recover error for {uuid}: {e}", exc_info=True)
    
    def list_trash(self, **kwargs):
        """List recordings in trash"""
        print(f"\n{Colors.BOLD}Fetching recordings from trash...{Colors.END}\n")
        return self.list_recordings(trash=True, **kwargs)


# ============================================================================
# CLI Argument Parser
# ============================================================================

def parse_date(date_str: str) -> datetime:
    """Parse date string in various formats"""
    from datetime import timezone
    
    formats = ["%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d/%m/%Y", "%Y%m%d"]
    
    for fmt in formats:
        try:
            # Parse the date and make it timezone-aware (UTC at midnight)
            dt = datetime.strptime(date_str, fmt)
            # Make it timezone-aware by setting to UTC
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    
    raise ValueError(f"Unable to parse date: {date_str}. Use format: YYYY-MM-DD")


def setup_logging(verbose: bool = False):
    """Setup logging configuration"""
    global logger
    
    log_level = logging.DEBUG if verbose else logging.INFO
    
    # Create logger
    logger = logging.getLogger('zoom_recorder')
    logger.setLevel(log_level)
    logger.handlers.clear()
    
    # File handler (always debug level)
    log_file = f"zoom-recorder_{datetime.now().strftime('%Y%m%d')}.log"
    fh = logging.FileHandler(log_file, encoding='utf-8')
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    ))
    logger.addHandler(fh)
    
    # Console handler (based on verbose flag)
    if verbose:
        ch = logging.StreamHandler()
        ch.setLevel(log_level)
        ch.setFormatter(logging.Formatter(
            '%(levelname)s: %(message)s'
        ))
        logger.addHandler(ch)
    
    logger.debug(f"Logging initialized (verbose={verbose})")


def main():
    parser = argparse.ArgumentParser(
        description="Zoom Recording Manager - Professional CLI for managing Zoom cloud recordings",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Validate configuration
  %(prog)s validate
  
  # List all recordings from last 30 days
  %(prog)s list
  
  # List with filters and export to CSV
  %(prog)s list --from 2024-01-01 --to 2024-12-31 --search "standup" --export csv
  
  # Show summary statistics
  %(prog)s list --summary
  
  # Download all recordings
  %(prog)s download
  
  # Download only video files from last week
  %(prog)s download --from 2024-01-20 --type video
  
  # Download with custom naming and directory
  %(prog)s download --pattern "{email}/{year}/{month}/{title}" --dir ./recordings
  
  # Interactive download selection
  %(prog)s download --interactive
  
  # Dry run (preview what would be downloaded)
  %(prog)s download --dry-run
  
  # Download specific meetings
  %(prog)s download --id 12345678 --id 87654321
  
  # Download in parallel with 5 workers
  %(prog)s download --workers 5
  
  # Delete recordings (move to trash)
  %(prog)s delete --id 12345678 --id 87654321
  
  # Permanently delete without confirmation
  %(prog)s delete --id 12345678 --permanent --yes
  
  # List trash
  %(prog)s trash list
  
  # Recover from trash
  %(prog)s trash recover --uuid "uuid1" --uuid "uuid2"
  
Verbose mode:
  Add --verbose to any command for detailed debug output
        """
    )
    
    parser.add_argument(
        "--config",
        default="zoom-config.json",
        help="Path to configuration file (default: zoom-config.json)"
    )
    
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose debug output"
    )
    
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
    # Validate command
    validate_parser = subparsers.add_parser("validate", help="Validate configuration and credentials")
    
    # List command
    list_parser = subparsers.add_parser("list", help="List recordings")
    list_parser.add_argument("--from", dest="from_date", help="Start date (YYYY-MM-DD)")
    list_parser.add_argument("--to", dest="to_date", help="End date (YYYY-MM-DD)")
    list_parser.add_argument("--search", help="Search term in meeting title")
    list_parser.add_argument("--account", help="Filter by account email")
    list_parser.add_argument("--id", action="append", dest="meeting_ids", help="Specific meeting ID (can be specified multiple times)")
    list_parser.add_argument("--min-duration", type=int, help="Minimum duration in minutes")
    list_parser.add_argument("--details", action="store_true", help="Show detailed file information")
    list_parser.add_argument("--summary", action="store_true", help="Show summary statistics")
    list_parser.add_argument("--export", choices=["csv", "json"], help="Export format")
    list_parser.add_argument("--export-file", help="Export filename (default: auto-generated)")
    
    # Download command
    download_parser = subparsers.add_parser("download", help="Download recordings")
    download_parser.add_argument("--from", dest="from_date", help="Start date (YYYY-MM-DD)")
    download_parser.add_argument("--to", dest="to_date", help="End date (YYYY-MM-DD)")
    download_parser.add_argument("--search", help="Search term in meeting title")
    download_parser.add_argument("--account", help="Filter by account email")
    download_parser.add_argument("--id", action="append", dest="meeting_ids", help="Specific meeting ID (can be specified multiple times)")
    download_parser.add_argument(
        "--type",
        action="append",
        choices=["video", "audio", "transcript", "chat", "timeline", "all"],
        help="File types to download (can be specified multiple times)"
    )
    download_parser.add_argument("--min-size", type=float, help="Minimum file size in MB")
    download_parser.add_argument("--max-size", type=float, help="Maximum file size in MB")
    download_parser.add_argument("--dir", help="Download directory (overrides config)")
    download_parser.add_argument(
        "--pattern",
        help="Naming pattern (variables: {account}, {email}, {date}, {title}, {year}, {month}, {day}, {id})"
    )
    download_parser.add_argument("--workers", type=int, help="Number of parallel downloads (overrides config)")
    download_parser.add_argument("--no-skip", action="store_true", help="Re-download existing files")
    download_parser.add_argument("--dry-run", action="store_true", help="Show what would be downloaded without downloading")
    download_parser.add_argument("--interactive", action="store_true", help="Interactively select recordings to download")
    
    # Delete command
    delete_parser = subparsers.add_parser("delete", help="Delete recordings")
    delete_parser.add_argument("--id", action="append", required=True, dest="meeting_ids", help="Meeting ID to delete (can be specified multiple times)")
    delete_parser.add_argument("--permanent", action="store_true", help="Permanently delete (otherwise move to trash)")
    delete_parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt")
    
    # Trash command
    trash_parser = subparsers.add_parser("trash", help="Manage trash")
    trash_subparsers = trash_parser.add_subparsers(dest="trash_command", help="Trash operations")
    
    trash_list_parser = trash_subparsers.add_parser("list", help="List recordings in trash")
    trash_list_parser.add_argument("--details", action="store_true", help="Show detailed information")
    trash_list_parser.add_argument("--summary", action="store_true", help="Show summary statistics")
    trash_list_parser.add_argument("--export", choices=["csv", "json"], help="Export format")
    trash_list_parser.add_argument("--export-file", help="Export filename")
    
    trash_recover_parser = trash_subparsers.add_parser("recover", help="Recover recordings from trash")
    trash_recover_parser.add_argument("--uuid", action="append", required=True, dest="uuids", help="Meeting UUID to recover (can be specified multiple times)")
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        sys.exit(1)
    
    # Setup logging
    setup_logging(args.verbose)
    
    # Show banner
    print(f"""
{Colors.DARK_CYAN}
    ╔═══════════════════════════════════════════════════════════╗
    ║                                                           ║
    ║           Zoom Recording Manager v2.0.0                  ║
    ║           Professional CLI Tool                          ║
    ║                                                           ║
    ╚═══════════════════════════════════════════════════════════╝
{Colors.END}
    """)
    
    # Load configuration
    try:
        config = Config.from_file(args.config)
    except SystemExit:
        sys.exit(1)
    
    # Update config from arguments
    if hasattr(args, "dir") and args.dir:
        config.download_dir = args.dir
    if hasattr(args, "pattern") and args.pattern:
        config.naming_pattern = args.pattern
    if hasattr(args, "workers") and args.workers:
        config.max_workers = args.workers
    if hasattr(args, "no_skip") and args.no_skip:
        config.skip_existing = False
    
    # Initialize manager
    try:
        manager = ZoomRecordingManager(config)
    except Exception as e:
        print(f"{Colors.RED}Failed to initialize: {e}{Colors.END}")
        logger.error(f"Initialization failed: {e}", exc_info=True)
        sys.exit(1)
    
    # Parse dates if provided
    from_date = None
    to_date = None
    
    if hasattr(args, "from_date") and args.from_date:
        try:
            from_date = parse_date(args.from_date)
        except ValueError as e:
            print(f"{Colors.RED}Error: {e}{Colors.END}")
            sys.exit(1)
    
    if hasattr(args, "to_date") and args.to_date:
        try:
            to_date = parse_date(args.to_date)
        except ValueError as e:
            print(f"{Colors.RED}Error: {e}{Colors.END}")
            sys.exit(1)
    
    # Execute command
    try:
        if args.command == "validate":
            success = manager.validate_config()
            sys.exit(0 if success else 1)
        
        elif args.command == "list":
            manager.list_recordings(
                from_date=from_date,
                to_date=to_date,
                search_term=args.search,
                account_filter=args.account,
                meeting_ids=args.meeting_ids,
                min_duration=args.min_duration,
                show_details=args.details,
                show_summary=args.summary,
                export_format=args.export,
                export_file=args.export_file
            )
        
        elif args.command == "download":
            manager.download_recordings(
                from_date=from_date,
                to_date=to_date,
                search_term=args.search,
                account_filter=args.account,
                meeting_ids=args.meeting_ids,
                file_types=args.type,
                min_size_mb=args.min_size,
                max_size_mb=args.max_size,
                dry_run=args.dry_run,
                interactive=args.interactive
            )
        
        elif args.command == "delete":
            manager.delete_recordings(
                meeting_ids=args.meeting_ids,
                permanent=args.permanent,
                confirm=not args.yes
            )
        
        elif args.command == "trash":
            if not args.trash_command:
                trash_parser.print_help()
            elif args.trash_command == "list":
                manager.list_trash(
                    show_details=args.details,
                    show_summary=args.summary,
                    export_format=args.export,
                    export_file=args.export_file
                )
            elif args.trash_command == "recover":
                manager.recover_recordings(args.uuids)
    
    except KeyboardInterrupt:
        print(f"\n\n{Colors.YELLOW}Interrupted by user{Colors.END}")
        sys.exit(130)
    except Exception as e:
        print(f"\n{Colors.RED}Error: {e}{Colors.END}")
        logger.error(f"Command failed: {e}", exc_info=True)
        if args.verbose:
            import traceback
            traceback.print_exc()
        sys.exit(1)


# ============================================================================
# Entry Point
# ============================================================================

if __name__ == "__main__":
    # Initialize logger placeholder (will be properly set up in main)
    logger = logging.getLogger('zoom_recorder')
    main()