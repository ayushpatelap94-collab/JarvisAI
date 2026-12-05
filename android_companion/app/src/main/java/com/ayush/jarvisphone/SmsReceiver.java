package com.ayush.jarvisphone;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.provider.Telephony;
import android.telephony.SmsMessage;

import java.util.HashMap;
import java.util.Map;

public class SmsReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (!Telephony.Sms.Intents.SMS_RECEIVED_ACTION.equals(intent.getAction())) return;
        try {
            SmsMessage[] messages = Telephony.Sms.Intents.getMessagesFromIntent(intent);
            if (messages == null || messages.length == 0) return;
            String sender = messages[0].getOriginatingAddress();
            StringBuilder body = new StringBuilder();
            for (SmsMessage message : messages) body.append(message.getMessageBody());
            Map<String, Object> values = new HashMap<>();
            values.put("from", sender == null ? "" : sender);
            values.put("text", body.toString());
            values.put("received_at", System.currentTimeMillis() / 1000.0);
            PhoneBridgeService.emitReliableEvent(context, "sms", values);
        } catch (Exception ignored) {}
    }
}
