# EduPulse Corporate — GitHub-এ তোলা আর Render-এ চালু করার নিয়ম

ভাইয়া, একটা একটা করে করো। প্রতিটা ধাপ শেষ হলে পরের ধাপে যাও।

## প্রথমে: GitHub-এ তোলা

১. GitHub-এ নতুন একটা repository বানাও, নাম দাও `edupulse-corporate`।
২. এই project-এর zipটা download করে Extract করো।
৩. Repository-তে **Add file → Upload files**-এ click করো।
৪. Extract করা folder-এর ভেতরের সব file আর folder বেছে নিয়ে upload করো।
   খেয়াল রেখো: `core`, `edupulse` folder দুইটা যেন ঠিকমতো ওঠে,
   আর `manage.py`, `requirements.txt`, `render.yaml` fileগুলো যেন থাকে।
৫. **Commit changes**-এ click করো।

## তারপর: Neon database

৬. Neon website-এ free account খুলে একটা Postgres database বানাও।
৭. Database-এর connection stringটা copy করে নিজের কাছে রাখো।
   ওটা আমাকে পাঠাবে না, GitHub-এও তুলবে না।

## তারপর: Render-এ চালু করা

৮. Render website-এ **New → Web Service**-এ click করো।
৯. তোমার `edupulse-corporate` GitHub repositoryটা বেছে নাও।
১০. `render.yaml` fileটা থাকায় build আর start command নিজে নিজে বসে যাবে।
১১. Service তৈরি হলে **Environment** tab-এ যাও, **Edit**-এ click করো,
    তারপর এইগুলো একটা একটা করে যোগ করো:
    - `DATABASE_URL` → Neon-এর connection stringটা paste করো
    - `GEMINI_API_KEY` → তোমার Gemini key paste করো (smart AI উত্তরের জন্য এটা লাগবেই) — model নিজে নিজে `gemini-3.8-flash` থেকে শুরু করে fallback করবে, আলাদা করে কিছু বসাতে হবে না
    - `GROQ_API_KEY` → Groq key paste করো (free backup ১, key পাবে groq.com-এ; না দিলেও চলবে)
    - `CEREBRAS_API_KEY` → Cerebras key paste করো (free backup ২, key পাবে cloud.cerebras.ai-এ; না দিলেও চলবে)
    - `OPENROUTER_API_KEY` → OpenRouter key paste করো (free backup ৩, key পাবে openrouter.ai-এ; না দিলেও চলবে)
    - `MISTRAL_API_KEY` → Mistral key paste করো (free backup ৪, key পাবে console.mistral.ai-এ; না দিলেও চলবে)
    - AI-এর ক্রম: Gemini → Groq → Cerebras → OpenRouter → Mistral। যেটার key দেবে না, সেটা নিজে নিজে বাদ যাবে
    - `DEMO_PASSWORD` → demo login-এর password নিজে বেছে লেখো। এটা কাউকে বলবে না, chat-এও পাঠাবে না
    - `DEBUG` → `False` লেখো
১২. **Save, rebuild, and deploy**-এ click করো। এক-দুই মিনিট লাগতে পারে।
১৩. **Live** দেখালে site-এর linkটা খোলো। Login page আসার কথা।

## শেষে: demo data বসানো

১৪. Render service-এর **Shell** tab-এ যাও।
১৫. এই commandটা লিখে Enter চাপো: `python manage.py seed_demo`
১৬. এবার site-এ login করো। Demo loginগুলো:
    - `superadmin`, `company_admin`, `branch_manager`, `trainer`,
      `employee1`, `team_lead`
    - সবার password: Render-এর Environment-এ তুমি `DEMO_PASSWORD`-এ
      যেটা বসিয়েছো সেটাই। ওটা এখানে লেখা নেই, কাউকে বলবেও না।
      Password বদলাতে চাইলে Render-এ `DEMO_PASSWORD` বদলে
      **Save, rebuild, and deploy** করলেই সব demo login-এর
      password বদলে যাবে।
১৭. Login-এর পর dashboard-এ live training session, branch, training billing, alert সব দেখবে।
    AI Bot page-এ গিয়ে জিজ্ঞেস করো: "What is the refund policy?"

## মনে রেখো

- সব গোপন key শুধু Render-এর Environment-এ থাকবে।
  Chat-এ, GitHub-এ, code-এ কখনো key লিখবে না।
- Demo password শুধু Render-এর `DEMO_PASSWORD`-এ থাকবে।
  আসল ব্যবহারের আগে ওটা বদলে নিও, আর demo user লাগলে মুছে দিও।
- Free Render ঘুমিয়ে থাকে, তাই প্রথমবার site খুলতে একটু সময় লাগতে পারে।
- কোথাও আটকে গেলে screenshot পাঠাও, আমি পরের clickটা বলে দেব।
  তবে key বা password-এর screenshot পাঠাবে না।


## AI bot-এর avatar আর voice

১. Site-এ login করে **AI Bot** page-এ যাও।
২. প্রথমে consent-এর বাক্সটায় tick দাও: "This is my photo or I have
   permission to use it" — মানে ছবিটা তোমার নিজের, অথবা ব্যবহারের
   অনুমতি আছে। Tick না দিলে ছবি উঠবে না।
৩. **Change avatar** button-এ click করলে file manager খুলবে।
   নিজের একটা ছবি বেছে নাও (JPG/PNG/WEBP/GIF, সবচেয়ে বেশি 2 MB)।
৪. ছবিটা bot-এর avatar হয়ে যাবে: এমনিতে আস্তে নড়বে, কথা বলার
   সময় মাথা নাড়বে আর sound-wave দেখাবে। **Remove avatar** দিলে
   ছবি মুছে যাবে।
৫. **🎤 Speak** button-এ click করে মুখে প্রশ্ন বললে bot শুনে উত্তর
   দেবে। Bangla বা English voice বেছে নেওয়া যায়।
৬. **Voice reply** tick দিলে bot উত্তরটা মুখে পড়ে শোনাবে।
   **Stop voice** দিলে থামবে।
৭. Voice-এর জন্য **Chrome browser** ব্যবহার করো। অন্য browser-এ
   voice input নাও চলতে পারে, তখন page-এই লেখা দেখাবে।
৮. সত্যি কথা: এটা ছবির animated avatar — নড়াচড়া আর wave আছে,
   কিন্তু সিনেমার মতো আসল মুখের video animation না। ওটার জন্য
   D-ID/HeyGen-এর মতো টাকার service লাগে।
৯. Render free-তে ছবি স্থায়ী থাকে না: নতুন deploy হলে avatar মুছে
   যেতে পারে, তখন আবার upload করতে হবে।
