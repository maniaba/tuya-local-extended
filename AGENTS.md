# Development instructions

Execute routine commands and reversible edits within the task. Get explicit approval before deleting files or directories, removing data, or using destructive Git operations such as `git reset --hard`, `git clean`, or a force push. Explain the action, its purpose, and its consequences before asking. Prior approval for the same action and scope still applies. Use the same approval boundary with equivalent tools or scripts.

Keep research checkouts in `/tmp` or an ignored `.research/` directory. Keep real device IDs, local keys, and packet captures out of the repository and test artifacts. Run tests with mocked LAN communication before making a compatibility claim. Keep standard Tuya Local devices owned by Tuya Local.
