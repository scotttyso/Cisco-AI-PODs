## File Server

Installers and devices fetch their boot media over HTTP while they are being deployed. This page manages the
folder this deployment server publishes: operating system and installer images, firmware, ignition and
configuration files, certificates, and other files that CIMC virtual media, Nexus POAP, or OpenShift nodes
download.

### What is performed

- **Upload** stores a file in the served media folder. Uploads accept ISO, image, firmware, archive,
  configuration, certificate, and checksum files up to 15 GB.
- **Refresh** rescans the folder, and the table shows the name, size, and modification time of each file.
- **Delete** removes the selected files from the server.
- Each file name is a link; the URL it points to is the address devices use to download the file.

### Steps

1. Select **Upload Files** and choose the file (for example the Nexus Dashboard image, the RHCOS or Rocky ISO,
   or a firmware bundle).
2. Wait for the upload to finish; the file appears in the table.
3. Copy the file's URL where a later page asks for a media or image URL (Nexus Dashboard cluster deployment,
   OpenShift installation media).
4. Delete media you no longer need to free disk space.

### Guidelines

- The folder is served over plain HTTP to installers and devices, so do not upload files that contain secrets.
- Check the checksum of large images against the vendor value after uploading.
- Keep at least as much free disk space as the largest file you plan to upload.
