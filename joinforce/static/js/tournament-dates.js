const deadlineInput = document.getElementById('registration_deadline');
const startInput = document.getElementById('start_at');
const dateError = document.getElementById('date-error');
const fullDate = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}$/;

function validateTournamentDates() {
  let error = '';
  for (const input of [deadlineInput, startInput]) {
    input.setCustomValidity('');
    if (input.value && !fullDate.test(input.value)) {
      error = 'Yılı dört hane gir.';
      input.setCustomValidity(error);
    }
  }
  if (!error && fullDate.test(deadlineInput.value) && fullDate.test(startInput.value)
      && deadlineInput.value > startInput.value) {
    error = 'Son başvuru zamanı başlangıç zamanından sonra olamaz.';
    deadlineInput.setCustomValidity(error);
  }
  dateError.textContent = error;
  dateError.hidden = !error;
}

deadlineInput.addEventListener('input', validateTournamentDates);
startInput.addEventListener('input', validateTournamentDates);
validateTournamentDates();
