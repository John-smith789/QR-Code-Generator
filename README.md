# QR Code Generator

A desktop QR code generator and scanner built with Python and Kivy.

## Features

- Create QR codes for text, URLs, Wi-Fi networks, email, contacts, phone numbers, SMS, WhatsApp, and locations.
- Scan QR codes with a connected camera or from an image.
- View and manage previously generated QR codes in the history.
- Configure QR code and scanner preferences.

Generated QR images and scan history are stored locally in the project.

## Requirements

- Python
- A camera for live scanning (optional; image scanning is also available)

Python dependencies are listed in `requirements.txt`.

## Setup

Open a terminal in the project folder, then run:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell prevents virtual environment activation, you can install the dependencies without activating it:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run

From the project folder, launch the application with:

```powershell
python main.py
```

Allow camera access in your operating system if you want to use live scanning.

## Tests

Run the test suite from the project folder:

```powershell
python -m unittest discover -s tests
```
