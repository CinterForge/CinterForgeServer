package cinterforge.nativechat;

import java.io.*;
import java.lang.instrument.*;
import java.lang.reflect.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import java.util.jar.JarFile;

/** Narrow, pinned Minecraft 26.4 server hook. No client or library dependency. */
public final class ChatAgent {
    private static final String TARGET = "net/minecraft/server/network/ServerGamePacketListenerImpl";
    private static final String SHA = "77904e59bac5ec870a6bad205ce6caf9b75d04f991e141ed5d450dbad5c0f848";
    private static final String OBJECTIVE = "cf_arcade_chat";
    private static final String TOKEN = System.getProperty("cinterforge.chat.token", "");
    private static final int EPOCH = Integer.getInteger("cinterforge.chat.epoch", 0);
    private static final PrintStream PIPE = new PrintStream(new FileOutputStream(FileDescriptor.out), true, StandardCharsets.UTF_8);
    private static void event(String value) { PIPE.println("CINTER_NATIVE_CHAT " + TOKEN + " " + value); }

    public static void premain(String path, Instrumentation instrumentation) throws Exception {
        if (!TOKEN.matches("[a-f0-9]{32}") || EPOCH <= 0) throw new IllegalArgumentException("Missing native chat session configuration");
        // Mojang's bundler creates a URLClassLoader whose parent is the platform
        // loader, not the application loader. Make the bridge visible to it.
        ClassFileTransformer transformer = new ClassFileTransformer() {
            @Override public byte[] transform(ClassLoader loader, String name, Class<?> cls, ProtectionDomain domain, byte[] bytes) {
                if (!TARGET.equals(name)) return null;
                try {
                    byte[] patched = patch(bytes);
                    event("READY");
                    return patched;
                } catch (Exception error) {
                    event("ERROR " + error.getMessage());
                    return null; // Unsupported native hook must not prevent vanilla startup.
                }
            }
        };
        instrumentation.appendToBootstrapClassLoaderSearch(new JarFile(path));
        instrumentation.addTransformer(transformer, false);
    }

    /** Replace exactly one invokevirtual with invokestatic, retaining the operand
     * stack, instruction offsets, stack maps and Mojang's chat spam limiter. */
    public static byte[] patch(byte[] input) throws Exception {
        String actual = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(input));
        if (!SHA.equals(actual)) throw new IllegalArgumentException("Unsupported 26.4 chat listener SHA-256: " + actual);
        int count = u2(input, 8), end = 10;
        for (int i=1; i<count; i++) {
            int tag=input[end++] & 255;
            switch(tag) {
                case 1: end += 2 + u2(input,end); break;
                case 3: case 4: case 9: case 10: case 11: case 12: case 17: case 18: end+=4; break;
                case 5: case 6: end+=8; i++; break;
                case 7: case 8: case 16: case 19: case 20: end+=2; break;
                case 15: end+=3; break;
                default: throw new IllegalArgumentException("Unsupported constant pool tag " + tag);
            }
        }
        // Exact pinned class: invokevirtual PlayerList.broadcastChatMessage #2753.
        int at=-1;
        for (int i=end; i<input.length-2; i++) {
            if ((input[i]&255)==0xb6 && u2(input,i+1)==2753) {
                if (at!=-1) throw new IllegalArgumentException("Ambiguous chat call site");
                at=i;
            }
        }
        if (at==-1) throw new IllegalArgumentException("Chat call site missing");
        byte[] body=input.clone(); body[at]=(byte)0xb8; body[at+1]=(byte)((count+5)>>8); body[at+2]=(byte)(count+5);
        ByteArrayOutputStream bytes=new ByteArrayOutputStream(input.length+200);
        DataOutputStream out=new DataOutputStream(bytes);
        out.write(body,0,8); out.writeShort(count+6); out.write(body,10,end-10);
        out.writeByte(1); out.writeUTF("cinterforge/nativechat/ChatAgent");
        out.writeByte(7); out.writeShort(count);
        out.writeByte(1); out.writeUTF("broadcast");
        out.writeByte(1); out.writeUTF("(Ljava/lang/Object;Ljava/lang/Object;Ljava/lang/Object;Ljava/lang/Object;)V");
        out.writeByte(12); out.writeShort(count+2); out.writeShort(count+3);
        out.writeByte(10); out.writeShort(count+1); out.writeShort(count+4);
        out.write(body,end,body.length-end); out.flush(); return bytes.toByteArray();
    }
    private static int u2(byte[] b,int i) { return ((b[i]&255)<<8)|(b[i+1]&255); }
    private static Class<?> type(Object player,String name) throws ClassNotFoundException {
        return Class.forName(name,false,player.getClass().getClassLoader());
    }
    private static Object invoke(Object receiver,String method,Class<?>[] args,Object... values) throws ReflectiveOperationException {
        return receiver.getClass().getMethod(method,args).invoke(receiver,values);
    }
    private static boolean focused(Object player) throws ReflectiveOperationException {
        if (EPOCH<=0) return false;
        Object level=invoke(player,"level",new Class<?>[0]);
        Object scoreboard=invoke(level,"getScoreboard",new Class<?>[0]);
        Object objective=invoke(scoreboard,"getObjective",new Class<?>[]{String.class},OBJECTIVE);
        if (objective==null) return false;
        Object score=invoke(scoreboard,"getPlayerScoreInfo",new Class<?>[]{type(player,"net.minecraft.world.scores.ScoreHolder"),type(player,"net.minecraft.world.scores.Objective")},player,objective);
        return score!=null && (int)type(player,"net.minecraft.world.scores.ReadOnlyScoreInfo").getMethod("value").invoke(score)==EPOCH;
    }
    /** Called after signed-message validation, before PlayerList broadcast. */
    public static void broadcast(Object list,Object message,Object player,Object chatType) {
        try {
            if (focused(player)) {
                String name=(String)invoke(player,"getScoreboardName",new Class<?>[0]);
                String text=(String)invoke(message,"signedContent",new Class<?>[0]);
                if (!name.matches("[A-Za-z0-9_]{1,16}")) throw new IllegalStateException("Invalid native player identity");
                event("INPUT "+name+" "+Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8)));
                return;
            }
            invoke(list,"broadcastChatMessage",new Class<?>[]{type(player,"net.minecraft.network.chat.PlayerChatMessage"),type(player,"net.minecraft.server.level.ServerPlayer"),type(player,"net.minecraft.network.chat.ChatType$Bound")},message,player,chatType);
        } catch (ReflectiveOperationException | RuntimeException error) {
            // Never leak a private command into global chat on failure.
            event("ERROR " + error.getClass().getSimpleName() + ": " + String.valueOf(error.getMessage()).replace('\n',' ').replace('\r',' '));
            throw new IllegalStateException("Native chat dispatch failed",error);
        }
    }
}
