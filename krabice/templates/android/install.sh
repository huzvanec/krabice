# Gradle installs the SDK itself. It only needs to find the licence that the owner accepted.
set -e
mkdir -p "$SHARED/sdk/licenses" "$SHARED/user"
printf '\n24333f8a63b6825ea9c5514f83c2829b004d1fee' > "$SHARED/sdk/licenses/android-sdk-license"
echo "The Android SDK is ready to be downloaded by Gradle."
