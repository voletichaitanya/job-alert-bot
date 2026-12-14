
import os
import re
from urllib.parse import parse_qs, urlparse
import json
import time
import smtplib
from pathlib import Path
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException


# ================= CONFIGURATION =================

EMAIL = os.getenv("EMAIL", "").strip()
PASSWORD = os.getenv("PASSWORD", "").strip()
APP_PASSWORD = os.getenv("APP_PASSWORD", "").replace(" ", "")

LOGIN_URL = (
    "https://placements.codegnan.com/"
    "login?from=%2Fstudent%2Fdashboard"
)

JOBS_URL = (
    "https://placements.codegnan.com/"
    "student/cr/job-listings?tab=open"
)

JOBS_FILE = Path("jobs.json")
DEBUG_DIR = Path("debug")


# ================= EMAIL ALERT =================


def send_email(current_jobs, new_jobs):
    if not EMAIL or not APP_PASSWORD:
        raise RuntimeError(
            "EMAIL or APP_PASSWORD is missing from GitHub Secrets."
        )

    total_jobs = len(current_jobs)
    total_new = len(new_jobs)

    if total_jobs == 0:
        subject = "Codegnan Job Alert: No Jobs Found"

        body = (
            "CODEGNAN JOB ALERT\n\n"
            "The Job Alert Bot executed successfully.\n\n"
            "No Open to Apply job opportunities were found "
            "on the Codegnan portal during this run.\n\n"
            "The next scheduled check will run automatically."
        )

    else:
        subject = (
            f"Codegnan Job Alert: {total_jobs} "
            f"Active Job(s) Found"
        )

        new_set = {job.casefold() for job in new_jobs}

        body = (
            "CODEGNAN JOB ALERT\n\n"
            f"Current active opportunities: {total_jobs}\n"
            f"Newly discovered opportunities: {total_new}\n\n"
        )

        if total_new:
            body += (
                "NEW OPPORTUNITIES:\n\n"
                "These listings were not present in your "
                "previous job history.\n\n"
            )

            for index, job in enumerate(new_jobs, start=1):
                body += f"{index}. {job}\n\n"

        else:
            body += (
                "No new opportunities were discovered "
                "during this run.\n\n"
            )

        body += (
            "\nALL CURRENT OPEN TO APPLY JOBS:\n\n"
        )

        for index, job in enumerate(current_jobs, start=1):
            status = (
                " [NEW]"
                if job.casefold() in new_set
                else ""
            )

            body += f"{index}. {job}{status}\n\n"

    message = MIMEMultipart()
    message["From"] = EMAIL
    message["To"] = EMAIL
    message["Subject"] = subject

    message.attach(
        MIMEText(body, "plain", "utf-8")
    )

    print("Connecting to Gmail SMTP...")

    with smtplib.SMTP(
        "smtp.gmail.com",
        587,
        timeout=30
    ) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()

        server.login(EMAIL, APP_PASSWORD)

        server.send_message(message)

    print("Email sent successfully.")
    print("Email subject:", subject)



# ================= JOB HISTORY =================

def load_old_jobs():
    if not JOBS_FILE.exists():
        return []

    try:
        data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))

        if not isinstance(data, list):
            raise ValueError("jobs.json must contain a list.")

        return data

    except (json.JSONDecodeError, OSError, ValueError) as exc:
        raise RuntimeError(
            f"Cannot safely read jobs.json: {exc}"
        ) from exc


def save_jobs(jobs):
    temporary = JOBS_FILE.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(jobs, indent=4, ensure_ascii=False),
        encoding="utf-8"
    )

    temporary.replace(JOBS_FILE)


# ================= DIAGNOSTICS =================

def save_debug(driver, name):
    DEBUG_DIR.mkdir(exist_ok=True)

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    prefix = DEBUG_DIR / f"{name}_{timestamp}"

    (prefix.with_suffix(".html")).write_text(
        driver.page_source,
        encoding="utf-8"
    )

    driver.save_screenshot(str(prefix.with_suffix(".png")))

    print(f"Debug files saved: {prefix}")


# ================= LOGIN =================

def find_visible(driver, selectors):
    for by, selector in selectors:
        for element in driver.find_elements(by, selector):
            if element.is_displayed() and element.is_enabled():
                return element

    return None


def login(driver):
    if not EMAIL or not PASSWORD:
        raise RuntimeError(
            "Configure EMAIL and PASSWORD in GitHub Secrets."
        )

    wait = WebDriverWait(driver, 25)

    # Open the direct login URL.
    driver.get(LOGIN_URL)

    print("Login URL:", driver.current_url)

    username = wait.until(
        lambda d: find_visible(d, [
            (By.ID, "username"),
            (By.NAME, "username"),
            (By.NAME, "email"),
            (By.ID, "email"),
            (By.CSS_SELECTOR, "input[type='email']")
        ])
    )

    password = wait.until(
        lambda d: find_visible(d, [
            (By.ID, "password"),
            (By.NAME, "password"),
            (By.CSS_SELECTOR, "input[type='password']")
        ])
    )

    username.clear()
    username.send_keys(EMAIL)

    password.clear()
    password.send_keys(PASSWORD)

    submit = wait.until(
        EC.element_to_be_clickable(
            (By.CSS_SELECTOR, "button[type='submit']")
        )
    )

    submit.click()

    # Wait for login to leave the login page.
    try:
        wait.until(
            lambda d: "/login" not in d.current_url.lower()
        )
    except TimeoutException:
        save_debug(driver, "login_failed")
        raise RuntimeError(
            "Login did not complete. Check the saved diagnostics."
        )

    print("Login successful. Current URL:", driver.current_url)


# ================= OPEN TO APPLY =================

def open_active_jobs(driver):
    # Navigate directly to the Open to Apply listings.
    driver.get(JOBS_URL)

    WebDriverWait(driver, 25).until(
        EC.presence_of_element_located((By.TAG_NAME, "body"))
    )

    time.sleep(3)

    if "/login" in driver.current_url.lower():
        save_debug(driver, "session_redirect")
        raise RuntimeError("The job portal redirected to login.")

    # Select the correct tab if the website has not selected it
    # automatically from ?tab=open.
    tabs = driver.find_elements(
        By.XPATH,
        "//*[self::a or self::button or @role='tab']"
        "[contains(translate(normalize-space(.),"
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),"
        "'open to apply')]"
    )

    for tab in tabs:
        if tab.is_displayed() and tab.is_enabled():
            try:
                tab.click()
                time.sleep(2)
                break
            except Exception:
                continue

    print("Active jobs URL:", driver.current_url)
    print("Page title:", driver.title)


# ================= EXTRACT ACTIVE JOBS =================

def clean_text(value):
    return " ".join(value.split())


OPEN_TAB = (
    By.XPATH,
    "//button[starts-with(translate(normalize-space(.),"
    "'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'open to apply')]",
)
JOB_CARD = (By.CSS_SELECTOR, "div.grid.grid-cols-1.gap-6 > article")
EMPTY_HEADING = (By.CSS_SELECTOR, "div.rounded-xl.border-dashed > p")


def read_jobs_state(driver):
    """Return (state, listings, explanation); never infer zero from missing rows."""
    page = urlparse(driver.current_url)
    if page.path.rstrip("/") != "/student/cr/job-listings" or (
        parse_qs(page.query).get("tab") != ["open"]
    ):
        return "pending", [], "Not on the Open to Apply results URL."

    tabs = [el for el in driver.find_elements(*OPEN_TAB) if el.is_displayed()]
    if len(tabs) != 1:
        return "pending", [], "Could not identify one visible Open to Apply tab."
    match = re.fullmatch(r"open to apply\s*\(\s*(\d+)\s*\)",
                         clean_text(tabs[0].text), flags=re.IGNORECASE)
    if match is None:
        return "pending", [], "The Open to Apply count is not available."
    total = int(match.group(1))

    cards = [el for el in driver.find_elements(*JOB_CARD) if el.is_displayed()]
    listings = []
    for card in cards:
        heading = [el for el in card.find_elements(By.CSS_SELECTOR, "h3")
                   if el.is_displayed() and clean_text(el.text)]
        detail = [el for el in card.find_elements(By.TAG_NAME, "button")
                  if el.is_displayed() and "view details" in clean_text(el.text).casefold()]
        if heading and detail and clean_text(card.text):
            listings.append(clean_text(card.text))
    if cards and len(listings) != len(cards):
        return "pending", [], "Some visible cards lacked a listing heading or details button."

    # Only read a legacy table if its headers identify it as a jobs table.
    if not cards:
        tables = []
        for table in driver.find_elements(By.CSS_SELECTOR, "table"):
            if not table.is_displayed():
                continue
            headers = [clean_text(h.text).casefold()
                       for h in table.find_elements(By.CSS_SELECTOR, "thead th")]
            company = any("company" in h or "employer" in h for h in headers)
            role = any(h in {"job", "position", "designation", "job title", "title"}
                       or "role" in h for h in headers)
            if company and role:
                tables.append(table)
        if len(tables) > 1:
            return "pending", [], "More than one visible jobs table."
        if tables:
            for row in tables[0].find_elements(By.CSS_SELECTOR, "tbody tr"):
                if not row.is_displayed():
                    continue
                values = [clean_text(cell.text)
                          for cell in row.find_elements(By.TAG_NAME, "td")]
                values = [value for value in values if value]
                if len(values) >= 2:
                    listings.append(" | ".join(values))

    empty_heading = any(
        el.is_displayed() and clean_text(el.text).casefold() == "no opportunities at the moment"
        for el in driver.find_elements(*EMPTY_HEADING)
    )

    if total == 0 and empty_heading and not cards and not listings:
        return "empty", [], "Zero count and visible empty message agree."
    if total > 0 and len(listings) == total and not empty_heading:
        return "ready", list({job.casefold(): job for job in listings}.values()), (
            f"Read {total} rendered listings."
        )
    return "pending", [], (
        f"Portal count: {total}; readable listings: {len(listings)}; "
        f"visible empty message: {empty_heading}. "
        "The layout may be unknown, still loading, or paginated."
    )


def extract_jobs(driver):
    last = "Waiting for the jobs section."

    def terminal_state(browser):
        nonlocal last
        try:
            state, jobs, last = read_jobs_state(browser)
            # Return a tuple because a confirmed empty list alone is falsey.
            return (state, jobs) if state in {"ready", "empty"} else False
        except StaleElementReferenceException:
            last = "The portal was still replacing its listings."
            return False

    try:
        state, jobs = WebDriverWait(driver, 30, poll_frequency=0.5).until(terminal_state)
    except TimeoutException as exc:
        save_debug(driver, "job_extraction_failed")
        raise RuntimeError(f"Could not verify Open to Apply. {last}") from exc

    print(f"Open to Apply: {state}. {last}")
    return jobs

# ================= MAIN =================


def check_jobs():
    options = Options()

    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")

    driver = webdriver.Chrome(options=options)

    try:
        # 1. Login to Codegnan
        login(driver)

        # 2. Open Open to Apply listings
        open_active_jobs(driver)

        # 3. Extract current active jobs
        current_jobs = extract_jobs(driver)

        # 4. Load previous job history
        old_jobs = load_old_jobs()

        old_set = {
            str(job).casefold()
            for job in old_jobs
        }

        # 5. Identify newly discovered jobs
        new_jobs = [
            job for job in current_jobs
            if job.casefold() not in old_set
        ]

        print("--------------------------------")
        print("Job Alert Bot Results")
        print("--------------------------------")

        print("Previously recorded jobs:", len(old_jobs))
        print("Current active jobs:", len(current_jobs))
        print("New jobs discovered:", len(new_jobs))

        # 6. Send an email EVERY successful execution
        print("Preparing email notification...")

        send_email(
            current_jobs=current_jobs,
            new_jobs=new_jobs
        )

        # 7. Preserve old history and add current jobs
        # Do not erase history when the portal has zero jobs.
        combined_jobs = list(old_jobs)

        combined_set = {
            str(job).casefold()
            for job in combined_jobs
        }

        for job in current_jobs:
            if job.casefold() not in combined_set:
                combined_jobs.append(job)
                combined_set.add(job.casefold())

        # 8. Save history only after email succeeds
        save_jobs(combined_jobs)

        print("Job history updated successfully.")
        print("Total jobs recorded in history:", len(combined_jobs))
        print("Job Alert Bot completed successfully.")

    except Exception as exc:
        print("ERROR:", str(exc))
        raise

    finally:
        driver.quit()



if __name__ == "__main__":
    check_jobs()
