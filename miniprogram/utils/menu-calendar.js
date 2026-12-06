const weekdays = ['一', '二', '三', '四', '五', '六', '日']
const twoDigits = value => String(value).padStart(2, '0')

function dateKey(date) {
  return `${date.getFullYear()}-${twoDigits(date.getMonth() + 1)}-${twoDigits(date.getDate())}`
}

function currentWeek(now = new Date()) {
  const todayKey = dateKey(now)
  const monday = now.getDate() - (now.getDay() + 6) % 7
  const weekDates = weekdays.map((weekday, index) => {
    const date = new Date(now.getFullYear(), now.getMonth(), monday + index, 12)
    const key = dateKey(date)
    const label = `${date.getMonth() + 1}月${date.getDate()}日`
    return { key, day: date.getDate(), weekday, label, today: key === todayKey }
  })
  return { todayKey, weekDates }
}

function selectedDay(date, { todayKey, weekDates }) {
  const selected = weekDates.find(item => item.key === date) || weekDates.find(item => item.today)
  return { menuDate: selected.key, menuDateLabel: selected.label, isToday: selected.key === todayKey }
}

module.exports = { currentWeek, selectedDay }
