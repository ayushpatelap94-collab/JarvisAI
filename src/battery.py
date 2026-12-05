import psutil

def get_battery():
    battery = psutil.sensors_battery()

    if battery is None:
        return "Battery information is not available."

    percent = battery.percent

    if battery.power_plugged:
        status = "Charging"
    else:
        status = "Not Charging"

    return f"Battery is {percent} percent. {status}."