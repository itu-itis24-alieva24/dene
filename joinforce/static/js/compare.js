const gameForm = document.querySelector('[data-comparison-game]');
if (gameForm) {
  gameForm.querySelector('select').addEventListener('change', () => gameForm.requestSubmit());
}
