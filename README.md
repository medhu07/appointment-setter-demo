# Appointment Setter

A configurable appointment-booking assistant for clinics, salons, consultants, and other service businesses. It guides customers through selecting a service, choosing an available time, and confirming an appointment—helping teams reduce manual scheduling work.

**[Launch the live demo →](https://appointment-setter-demo.onrender.com)**

## Try the demo

The interactive demo uses a sample dental clinic to demonstrate the customer booking experience and clinic controls.

1. Select **Start a booking** and choose a service.
2. Choose an available date and time.
3. Enter an invented name and email address, then confirm the appointment.
4. View the appointment in the sample calendar or try cancelling it.
5. Turn bookings off to see the clinic-closed response, then turn them back on.

The hosted demo is a browser-based preview. It does **not** send WhatsApp messages, send email invitations, or create events in a connected Google Calendar. Calendar links let visitors add a sample appointment themselves.

## Features

- **Guided booking:** Button-based service, date, time, and confirmation choices.
- **Availability checks:** Opening hours, existing busy periods, appointment duration, buffers, and booking notice rules.
- **Appointment management:** Confirmation, appointment lookup, and cancellation.
- **Clinic controls:** A booking switch that keeps bookings closed until switched on again.
- **Customer details:** Name and email collection within the sample booking flow.
- **Calendar options:** Google Calendar links and downloadable calendar events.
- **Reusable configuration:** Business details, services, timezone, working hours, and booking policies defined in JSON.
- **Visitor isolation:** Separate temporary SQLite databases for each demo visitor.

## Demo and production scope

| Capability | Hosted demo | Production setup |
| --- | --- | --- |
| Customer experience | Interactive browser chat | Business WhatsApp number after setup |
| Availability | Sample calendar | Authorized Google Calendar connection |
| Appointment records | Temporary, isolated SQLite data | Durable storage and backups required |
| Calendar invitations | Calendar link or file | Calendar-owner authorization and integration testing required |
| Business settings | Example dental clinic | Client-specific configuration |

The repository includes Google Calendar and WhatsApp integration components. The hosted entry point runs with sample data and does not enable those live integrations. A production rollout requires provider credentials, webhook configuration, persistent storage, access controls, and end-to-end validation.

## Technology

- **Backend:** Python and WSGI, served with Waitress
- **Frontend:** HTML, CSS, and JavaScript
- **Data storage:** SQLite
- **Hosting:** Render
- **Integration components:** Google Calendar API and WhatsApp Cloud API

## Project structure

```text
config/clients/demo.json   Sample business and booking configuration
demo/                     Browser interface and static assets
tools/                    Booking logic, storage, and integration components
tools/hosted_demo.py       Isolated public-demo entry point
docs/render_demo.md        Hosting notes and demo limitations
render.yaml               Render deployment template
requirements.txt          Python dependencies
```

## Run locally

Use Python 3.13 and install the dependencies in a virtual environment:

```bash
python -m venv .venv
```

Activate the environment:

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

```bash
# macOS / Linux
source .venv/bin/activate
```

Install dependencies and start the local demo:

```bash
pip install -r requirements.txt
python -m tools.demo_web
```

## Deployment

**Live demo: [appointment-setter-demo.onrender.com](https://appointment-setter-demo.onrender.com)**

| Setting | Value |
| --- | --- |
| Runtime | Python |
| Build command | `pip install -r requirements.txt` |
| Start command | `python -m tools.hosted_demo` |
| Health check | `/health` |

The hosted server binds to `0.0.0.0` and uses the `PORT` environment variable. `render.yaml` provides a deployment template; the current service was created directly in Render.

## Data and credentials

Use invented customer details when demonstrating the application. Hosted sessions expire after one hour of inactivity, and all sample records are lost when the process restarts. Agency contact collection is disabled in the public demo.

Keep `.env`, credentials, real client configuration, and customer databases out of version control. No Google or Meta credentials are required for the hosted sample demo.
