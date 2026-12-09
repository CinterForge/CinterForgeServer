// Native form presentation only. No application action routing or authority.
import { ActionFormData, ModalFormData } from '@minecraft/server-ui';

function text(value, limit, multiline=false) {
  if (typeof value !== 'string' || value.length > limit ||
      (multiline ? /[\x00-\x09\x0b-\x1f\x7f]/ : /[\x00-\x1f\x7f]/).test(value))
    throw new Error('Invalid native form text');
  return value;
}

function canceled(response) {
  if (!response.canceled) return false;
  if (response.cancelationReason && response.cancelationReason !== 'UserClosed')
    throw new Error('Native form canceled: '+response.cancelationReason);
  return true;
}

// Return null on user cancellation, otherwise a selected index and optional text.
// The caller associates the index with a trusted action and authorizes it.
export async function showActionForm(player, view) {
  if (!view || !Array.isArray(view.buttons) || !view.buttons.length || view.buttons.length > 32)
    throw new Error('Invalid native action form');
  const title = text(view.title, 80);
  const form = new ActionFormData().title(title).body(text(view.body, 1600, true));
  for (const button of view.buttons) {
    form.button(text(button.label, 256));
    if (button.input) {
      const input = button.input;
      text(input.label, 80); text(input.placeholder, 80);
      if (!Number.isSafeInteger(input.maxLength) || input.maxLength < 1 || input.maxLength > 4096)
        throw new Error('Invalid native text input limit');
    }
  }
  const result = await form.show(player);
  if (canceled(result)) return null;
  const index = result.selection;
  if (!Number.isSafeInteger(index) || index < 0 || index >= view.buttons.length) return null;
  const input = view.buttons[index].input;
  if (!input) return {index};
  const response = await new ModalFormData().title(title).textField(input.label, input.placeholder).show(player);
  if (canceled(response)) return null;
  return {index, value:String(response.formValues?.[0] ?? '').trim().slice(0,input.maxLength)};
}
