"""
Network resilience utilities for Schwab CLI application
Provides monitoring, configuration, and helper functions for network connectivity
"""

import logging
import time
import sys
from datetime import datetime
from typing import Dict, Any, Optional
import requests

# Configure logging
logger = logging.getLogger(__name__)

class NetworkMonitor:
    """Monitor network connectivity and provide statistics"""
    
    def __init__(self):
        self.reset_stats()
    
    def reset_stats(self):
        """Reset all network statistics"""
        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.retry_attempts = 0
        self.connection_errors = 0
        self.timeout_errors = 0
        self.start_time = datetime.now()
    
    def record_request(self, success: bool, retries: int = 0, error_type: str = None):
        """Record a network request and its outcome"""
        self.total_requests += 1
        self.retry_attempts += retries
        
        if success:
            self.successful_requests += 1
        else:
            self.failed_requests += 1
            if error_type == 'connection':
                self.connection_errors += 1
            elif error_type == 'timeout':
                self.timeout_errors += 1
    
    def get_stats(self) -> Dict[str, Any]:
        """Get current network statistics"""
        runtime = datetime.now() - self.start_time
        success_rate = (self.successful_requests / self.total_requests * 100) if self.total_requests > 0 else 0
        
        return {
            'runtime_seconds': runtime.total_seconds(),
            'total_requests': self.total_requests,
            'successful_requests': self.successful_requests,
            'failed_requests': self.failed_requests,
            'success_rate_percent': success_rate,
            'retry_attempts': self.retry_attempts,
            'connection_errors': self.connection_errors,
            'timeout_errors': self.timeout_errors,
            'avg_retries_per_request': self.retry_attempts / self.total_requests if self.total_requests > 0 else 0
        }
    
    def print_stats(self):
        """Print formatted network statistics"""
        stats = self.get_stats()
        runtime_minutes = stats['runtime_seconds'] / 60
        
        print("\n" + "="*50)
        print("NETWORK RESILIENCE STATISTICS")
        print("="*50)
        print(f"Runtime: {runtime_minutes:.1f} minutes")
        print(f"Total requests: {stats['total_requests']}")
        print(f"Successful: {stats['successful_requests']}")
        print(f"Failed: {stats['failed_requests']}")
        print(f"Success rate: {stats['success_rate_percent']:.1f}%")
        print(f"Total retry attempts: {stats['retry_attempts']}")
        print(f"Connection errors (WinError 10054): {stats['connection_errors']}")
        print(f"Timeout errors: {stats['timeout_errors']}")
        print(f"Average retries per request: {stats['avg_retries_per_request']:.2f}")
        print("="*50)

# Global monitor instance
_network_monitor = NetworkMonitor()

def get_network_monitor() -> NetworkMonitor:
    """Get the global network monitor instance"""
    return _network_monitor

class NetworkConfig:
    """Configuration class for network resilience settings"""
    
    # Default retry settings
    DEFAULT_MAX_RETRIES = 3
    DEFAULT_BACKOFF_FACTOR = 1.0
    DEFAULT_TIMEOUT = (10, 60)  # (connection, read)
    
    # Specific settings for different operations
    OPERATION_CONFIGS = {
        'quotes': {
            'max_retries': 3,
            'backoff_factor': 0.5,
            'timeout': (5, 30)
        },
        'orders': {
            'max_retries': 5,
            'backoff_factor': 1.0,
            'timeout': (10, 60)
        },
        'account_info': {
            'max_retries': 3,
            'backoff_factor': 1.0,
            'timeout': (10, 45)
        },
        'trend_monitoring': {
            'max_retries': 2,
            'backoff_factor': 0.3,
            'timeout': (5, 20)
        }
    }
    
    @classmethod
    def get_config(cls, operation: str) -> Dict[str, Any]:
        """Get configuration for a specific operation"""
        return cls.OPERATION_CONFIGS.get(operation, {
            'max_retries': cls.DEFAULT_MAX_RETRIES,
            'backoff_factor': cls.DEFAULT_BACKOFF_FACTOR,
            'timeout': cls.DEFAULT_TIMEOUT
        })

def log_network_event(event_type: str, details: str):
    """Log network events with timestamp"""
    timestamp = datetime.now().strftime("%H:%M:%S")
    logger.info(f"[{timestamp}] {event_type}: {details}")
    
    # Also print to console for immediate feedback
    if event_type in ['CONNECTION_ERROR', 'RETRY_ATTEMPT']:
        print(f"[{timestamp}] Network: {details}")

def test_network_connectivity() -> bool:
    """Test basic network connectivity"""
    try:
        # Test with a quick HTTP request to a reliable endpoint
        response = requests.get('https://httpbin.org/status/200', timeout=5)
        return response.status_code == 200
    except Exception:
        return False

def diagnose_network_issues():
    """Diagnose and provide suggestions for network issues"""
    print("\n" + "="*60)
    print("NETWORK DIAGNOSTICS")
    print("="*60)
    
    # Test basic connectivity
    print("Testing basic internet connectivity...")
    if test_network_connectivity():
        print("✓ Basic internet connectivity: OK")
    else:
        print("✗ Basic internet connectivity: FAILED")
        print("  Suggestion: Check your internet connection")
    
    # Check DNS resolution
    try:
        import socket
        socket.gethostbyname('api.schwabapi.com')
        print("✓ DNS resolution for Schwab API: OK")
    except Exception as e:
        print(f"✗ DNS resolution failed: {e}")
        print("  Suggestion: Check DNS settings or try different DNS servers")
    
    # Test Schwab API endpoint reachability
    try:
        response = requests.head('https://api.schwabapi.com', timeout=10)
        print("✓ Schwab API endpoint reachable")
    except requests.exceptions.ConnectionError:
        print("✗ Cannot reach Schwab API endpoint")
        print("  Suggestion: Check firewall/proxy settings")
    except requests.exceptions.Timeout:
        print("✗ Schwab API endpoint timeout")
        print("  Suggestion: Network may be slow, retries will help")
    except Exception as e:
        print(f"✗ Schwab API test failed: {e}")
    
    print("\nRECOMMENDATIONS:")
    print("1. The application now includes automatic retry logic")
    print("2. Connection errors (WinError 10054) are handled automatically")
    print("3. If you see frequent 'Network resilience active' messages, this is normal")
    print("4. For persistent issues, try restarting your router/modem")
    print("5. Consider using a wired connection instead of WiFi")
    print("="*60)

def setup_network_logging():
    """Setup logging specifically for network events"""
    # Create a specific logger for network events
    network_logger = logging.getLogger('schwab_cli.network')
    network_logger.setLevel(logging.INFO)
    
    # Create file handler for network logs
    try:
        handler = logging.FileHandler('schwab_cli_network.log')
        formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        handler.setFormatter(formatter)
        network_logger.addHandler(handler)
    except Exception:
        # If we can't create the log file, continue without it
        pass
    
    return network_logger

# Initialize network logging
network_logger = setup_network_logging()

def log_api_call(endpoint: str, success: bool, response_time: float, 
                error: Optional[str] = None, retries: int = 0):
    """Log API call details for monitoring"""
    status = "SUCCESS" if success else "FAILED"
    message = f"API {status}: {endpoint} ({response_time:.3f}s)"
    
    if retries > 0:
        message += f" [retries: {retries}]"
    
    if error:
        message += f" [error: {error}]"
    
    network_logger.info(message)
    _network_monitor.record_request(success, retries, 
                                   'connection' if 'ConnectionError' in str(error) else 
                                   'timeout' if 'Timeout' in str(error) else None)

def print_troubleshooting_tips():
    """Print helpful troubleshooting tips for network issues"""
    print("\n" + "="*60)
    print("NETWORK TROUBLESHOOTING TIPS")
    print("="*60)
    print("If you're experiencing connection issues:")
    print("")
    print("1. AUTOMATIC RETRIES ARE ACTIVE")
    print("   - The app automatically retries failed requests")
    print("   - You'll see 'Network resilience active' messages")
    print("   - This is normal and expected behavior")
    print("")
    print("2. COMMON CAUSES OF WINERROR 10054:")
    print("   - ISP/Router connection drops")
    print("   - WiFi signal interference")
    print("   - Network congestion")
    print("   - Temporary server-side issues")
    print("")
    print("3. WHAT THE APP DOES AUTOMATICALLY:")
    print("   - Retries failed requests with exponential backoff")
    print("   - Maintains connection pools for efficiency")
    print("   - Handles temporary network interruptions")
    print("   - Continues running despite connection issues")
    print("")
    print("4. WHEN TO TAKE MANUAL ACTION:")
    print("   - If errors persist for >5 minutes")
    print("   - If success rate drops below 50%")
    print("   - If you see firewall/proxy errors")
    print("")
    print("5. MANUAL FIXES TO TRY:")
    print("   - Restart your router/modem")
    print("   - Switch from WiFi to wired connection")
    print("   - Check for ISP outages")
    print("   - Temporarily disable VPN if using one")
    print("   - Run network diagnostic: diagnose_network_issues()")
    print("="*60)
