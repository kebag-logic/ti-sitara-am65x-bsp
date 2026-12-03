# Changelog

## Unreleased: 3.96.1

Reserved for the next distinct build. Add its changes before building.

## 3.96.0

Initial versioned Bosphorus bridge release for PocketBeagle 2 with Ethernet Cap, combining USB audio and AVDECC control with Milan Ethernet.

Includes eight traffic queues, ordered control traffic, disabled PAUSE and EEE, talker recovery, asynchronous saved-state updates, and compiled device-tree policy checks.

Board identity and SSH host keys are created at first boot and retained on the persistent partition. Public images contain no provisioned keys.

USB host discovery requires an active Ethernet link. A fix is pending.

The owner selected MAJOR 3 and MINOR 96 for this release. Subsequent build changes increment PATCH.
